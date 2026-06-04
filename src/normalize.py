"""Normaliza o JSON bruto do actor Apify em NormalizedReview.

Pontos-chave do HANDOFF:
  - §3/§6.2 LGPD: o nome do autor NUNCA é armazenado. Ele é usado apenas para
    derivar um author_hash não-PII e então descartado nesta camada.
  - §6.2 dedup_key: se o actor expõe um ID estável de resenha, usamos ele;
    senão, hash determinístico de (ml_item_id | review_date | rating | review_text).
  - O formato do actor é confirmado na validação (§5); por isso mapeamos campos
    por uma lista de aliases comuns, tolerante a variações.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date, datetime, timedelta

from .models import NormalizedReview

# Aliases tolerantes — a validação (§5) confirma quais o actor escolhido usa.
_TEXT_KEYS = ("review_text", "text", "content", "review", "body", "comment", "opinion")
_TITLE_KEYS = ("title", "review_title", "headline", "subject")
_RATING_KEYS = ("rating", "stars", "score", "star_rating", "rate")
_DATE_KEYS = ("review_date", "date", "created_at", "datePublished", "published_at")
_VERIFIED_KEYS = ("verified_purchase", "verified", "is_verified", "verifiedPurchase")
_HELPFUL_KEYS = ("helpful_count", "helpful", "likes", "reviewLikes", "helpfulVotes")
_AUTHOR_KEYS = ("author", "author_name", "user", "username", "reviewer", "name", "nickname")
# O actor escolhido (§5) entrega a data como texto relativo em PT (ex.: "Hoje",
# "Há 2 meses"). Tentamos a data absoluta primeiro; estes são o fallback.
_RELATIVE_DATE_KEYS = ("date_str", "date_text", "relative_date", "dateText", "fecha")

_WORD_NUM = {
    "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5,
    "seis": 6, "sete": 7, "oito": 8, "nove": 9, "dez": 10,
}
_UNIT_DAYS = {"dia": 1, "semana": 7, "mes": 30, "ano": 365}  # mês/ano são aproximados


def _strip_accents(s: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn"
    )


def parse_relative_pt_date(text, today: date | None = None) -> date | None:
    """Converte datas relativas em PT ('Hoje', 'Ontem', 'Há 2 meses') em date.

    Aproximado para semanas/meses/anos. `today` é injetável para testes.
    A dedup não depende disto (usa o `id` estável do actor, §5/§6.2), então a
    natureza aproximada/variável no tempo não afeta a idempotência.
    """
    if today is None:
        today = date.today()
    if not text:
        return None
    s = _strip_accents(str(text).strip().lower())
    if not s:
        return None
    if s == "hoje":
        return today
    if s == "ontem":
        return today - timedelta(days=1)
    if s == "anteontem":
        return today - timedelta(days=2)
    # "há 2 meses", "há um mês", "2 meses atrás" ...
    m = re.search(
        r"(\d+|um|uma|dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez)\s+"
        r"(dia|semana|mes|ano)",
        s,
    )
    if m:
        qty = int(m.group(1)) if m.group(1).isdigit() else _WORD_NUM.get(m.group(1), 1)
        return today - timedelta(days=qty * _UNIT_DAYS[m.group(2)])
    return None


def _first(item: dict, keys: tuple[str, ...]):
    for k in keys:
        if k in item and item[k] not in (None, ""):
            return item[k]
    return None


def _to_int(value) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    m = re.search(r"\d+", str(value))
    return int(m.group()) if m else None


def _to_bool(value) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    if s in ("true", "1", "sim", "yes", "compra verificada", "verified"):
        return True
    if s in ("false", "0", "nao", "não", "no"):
        return False
    return None


def _to_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):  # epoch (s ou ms)
        ts = value / 1000 if value > 1e12 else value
        try:
            return datetime.utcfromtimestamp(ts).date()
        except (OverflowError, OSError, ValueError):
            return None
    s = str(value).strip()
    # ISO e variações comuns; tenta o prefixo de data primeiro.
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _author_hash(value) -> str | None:
    """Hash não-reversível-para-nome do autor (não-PII). Nome é descartado."""
    if value is None:
        return None
    s = str(value).strip().lower()
    if not s:
        return None
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def compute_dedup_key(
    *,
    ml_item_id: str,
    review_id: str | None,
    review_date: date | None,
    rating: int | None,
    review_text: str,
) -> str:
    """ID estável quando disponível; senão hash determinístico (§6.2).

    O hash inclui ml_item_id para reduzir colisão entre textos curtos idênticos
    ("ótimo", "excelente") de produtos diferentes — risco citado no §6.2,
    agravado por não termos o nome do autor (LGPD).
    """
    if review_id:
        return f"mlid:{ml_item_id}:rid:{review_id}"
    raw = "|".join(
        [
            ml_item_id,
            review_date.isoformat() if review_date else "",
            str(rating) if rating is not None else "",
            review_text.strip(),
        ]
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"mlid:{ml_item_id}:hash:{digest}"


def normalize_item(
    item: dict,
    *,
    ml_item_id: str,
    category: str,
    review_id_field: str | None = None,
) -> NormalizedReview:
    """Converte um item bruto do dataset em NormalizedReview.

    review_id_field: nome do campo de ID estável confirmado na validação (§5).
    Levanta ValueError se o item não tem texto utilizável (linha é descartada
    pelo chamador).
    """
    text = _first(item, _TEXT_KEYS)
    if not text or not str(text).strip():
        raise ValueError("item sem texto de resenha")
    text = str(text).strip()

    rating = _to_int(_first(item, _RATING_KEYS))
    # Data absoluta primeiro; se ausente, tenta o texto relativo em PT (§5).
    review_date = _to_date(_first(item, _DATE_KEYS))
    if review_date is None:
        review_date = parse_relative_pt_date(_first(item, _RELATIVE_DATE_KEYS))

    review_id = None
    if review_id_field:
        rid = item.get(review_id_field)
        review_id = str(rid).strip() if rid not in (None, "") else None

    # Nome do autor: usado só para hash; nunca propagado adiante (LGPD).
    author_raw = _first(item, _AUTHOR_KEYS)

    return NormalizedReview(
        ml_item_id=ml_item_id,
        category=category,
        dedup_key=compute_dedup_key(
            ml_item_id=ml_item_id,
            review_id=review_id,
            review_date=review_date,
            rating=rating,
            review_text=text,
        ),
        rating=rating,
        title=(str(_first(item, _TITLE_KEYS)).strip() if _first(item, _TITLE_KEYS) else None),
        review_text=text,
        review_date=review_date,
        verified_purchase=_to_bool(_first(item, _VERIFIED_KEYS)),
        helpful_count=_to_int(_first(item, _HELPFUL_KEYS)),
        author_hash=_author_hash(author_raw),
    )
