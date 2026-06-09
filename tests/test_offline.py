"""Testes offline (sem rede): normalização, dedup, LGPD e guardas de config.

Rode com:  .venv/Scripts/python.exe -m tests.test_offline
"""
from __future__ import annotations

import os
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")  # console Windows (cp932/cp1252)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import date  # noqa: E402

from src.normalize import (  # noqa: E402
    compute_dedup_key,
    normalize_item,
    parse_relative_pt_date,
)
from src.models import ProductInput  # noqa: E402
from src.products import enrich_product, resolve_product_name  # noqa: E402

failures = []


def check(name: str, cond: bool, detail: str = "") -> None:
    status = "PASS" if cond else "FAIL"
    if not cond:
        failures.append(f"{name}: {detail}")
    print(f"  [{status}] {name}" + (f" — {detail}" if detail and not cond else ""))


# --- 1. Normalização de um item "feliz" com aliases variados -----------------
item = {
    "text": "Senti muito mais energia depois de 3 semanas, exames melhoraram.",
    "stars": 5,
    "date": "2025-03-14",
    "headline": "Funcionou de verdade",
    "reviewer": "João da Silva",
    "verified": "true",
    "likes": 7,
    "review_id": "ML-OPINION-99887",
}
r = normalize_item(item, ml_item_id="MLB25683624", category="vitamina-d",
                   review_id_field="review_id")
check("texto mapeado", r.review_text.startswith("Senti muito"))
check("rating 1..5", r.rating == 5)
check("data parseada", str(r.review_date) == "2025-03-14")
check("titulo mapeado", r.title == "Funcionou de verdade")
check("verified bool", r.verified_purchase is True)
check("helpful int", r.helpful_count == 7)

# --- 2. LGPD: nome do autor NUNCA aparece, só hash --------------------------
dump = r.model_dump()
check("sem nome de autor (LGPD)", "João" not in str(dump) and "Silva" not in str(dump))
check("author_hash presente e não-PII", bool(r.author_hash) and "joão" not in r.author_hash.lower())

# --- 3. dedup_key estável usa o review_id quando disponível ------------------
check("dedup usa review_id", "rid:ML-OPINION-99887" in r.dedup_key)

# --- 4. dedup_key determinístico (hash) é estável e inclui ml_item_id --------
k1 = compute_dedup_key(ml_item_id="MLB1", review_id=None, review_date=None,
                       rating=5, review_text="ótimo")
k2 = compute_dedup_key(ml_item_id="MLB1", review_id=None, review_date=None,
                       rating=5, review_text="ótimo")
k3 = compute_dedup_key(ml_item_id="MLB2", review_id=None, review_date=None,
                       rating=5, review_text="ótimo")
check("hash determinístico (mesmo input = mesma chave)", k1 == k2)
check("hash separa produtos (anti-colisão §6.2)", k1 != k3)

# --- 5. Item sem texto é rejeitado (chamador descarta) ----------------------
try:
    normalize_item({"stars": 4}, ml_item_id="MLB1", category="creatina")
    check("rejeita item sem texto", False, "deveria ter levantado ValueError")
except ValueError:
    check("rejeita item sem texto", True)

# --- 6. rating fora de 1..5 vira None (não derruba a linha) ------------------
r2 = normalize_item({"text": "bom", "rating": 9}, ml_item_id="MLB1", category="creatina")
check("rating inválido -> None", r2.rating is None)

# --- 6b. Parser de data relativa em PT (formato do actor saswave, §5) -------
ref = date(2026, 6, 3)
check("data relativa: Hoje", parse_relative_pt_date("Hoje", today=ref) == ref)
check("data relativa: Ontem", parse_relative_pt_date("Ontem", today=ref) == date(2026, 6, 2))
check("data relativa: Há 2 meses", parse_relative_pt_date("Há 2 meses", today=ref) == date(2026, 4, 4))
check("data relativa: há um mês", parse_relative_pt_date("há um mês", today=ref) == date(2026, 5, 4))
check("data relativa: 3 dias atrás", parse_relative_pt_date("3 dias atrás", today=ref) == date(2026, 5, 31))
check("data relativa: vazio -> None", parse_relative_pt_date("", today=ref) is None)
# Integração: item no formato real do actor saswave (date vazio, date_str relativo)
saswave_item = {"id": 2934263063, "rating": 5, "sku": "MLB25683624",
                "content": "Senti mais energia.", "date": "", "date_str": "Hoje"}
rs = normalize_item(saswave_item, ml_item_id="MLB25683624", category="vitamina-d",
                    review_id_field="id")
check("item saswave: dedup usa id", rs.dedup_key == "mlid:MLB25683624:rid:2934263063")
check("item saswave: date_str parseado", rs.review_date is not None)

# --- 6c. product_name: catálogo e preservação no upsert ----------------------
catalog = [
    ProductInput(
        ml_item_id="MLB18725310",
        url="https://www.mercadolivre.com.br/p/MLB18725310",
        category="creatina",
        product_name="Soldiers Nutrition Creatina Monohidratada 1kg",
    )
]
bare = ProductInput(
    ml_item_id="MLB18725310",
    url="https://www.mercadolivre.com.br/p/MLB18725310",
    category="creatina",
)
check(
    "resolve usa catálogo quando product_name ausente",
    resolve_product_name(product=bare, catalog=catalog)
    == "Soldiers Nutrition Creatina Monohidratada 1kg",
)
check(
    "resolve preserva nome explícito",
    resolve_product_name(
        product=ProductInput(
            ml_item_id="MLB18725310",
            url=bare.url,
            category="creatina",
            product_name="Nome manual",
        ),
        catalog=catalog,
        existing_name="Nome antigo",
    )
    == "Nome manual",
)
check(
    "resolve usa valor existente no banco",
    resolve_product_name(product=bare, existing_name="Nome gravado") == "Nome gravado",
)
enriched = enrich_product(bare, catalog)
check(
    "enrich preenche product_name do catálogo",
    enriched.product_name == "Soldiers Nutrition Creatina Monohidratada 1kg",
)

# --- 7. Guarda de config contra placeholder e anon key ----------------------
os.environ["APIFY_TOKEN"] = "apify_api_[seu token aqui]"
os.environ["SUPABASE_URL"] = "https://x.supabase.co"
os.environ["SUPABASE_SERVICE_ROLE_KEY"] = "x"
import importlib  # noqa: E402
import src.config as cfg  # noqa: E402
importlib.reload(cfg)
try:
    cfg.load_settings(require_actor=False)
    check("rejeita token placeholder", False, "deveria ter bloqueado")
except cfg.ConfigError as e:
    check("rejeita token placeholder", "placeholder" in str(e).lower())

# anon key (JWT com role=anon) deve ser rejeitada
import base64 as _b64  # noqa: E402
import json as _json  # noqa: E402
anon_payload = _b64.urlsafe_b64encode(_json.dumps({"role": "anon"}).encode()).decode().rstrip("=")
anon_jwt = f"eyJhbGciOiJIUzI1NiJ9.{anon_payload}.sig"
os.environ["APIFY_TOKEN"] = "apify_api_realtoken123456"
os.environ["SUPABASE_SERVICE_ROLE_KEY"] = anon_jwt
importlib.reload(cfg)
try:
    cfg.load_settings(require_actor=False)
    check("rejeita chave anon (RLS)", False, "deveria ter bloqueado")
except cfg.ConfigError as e:
    check("rejeita chave anon (RLS)", "anon" in str(e).lower())

print()
if failures:
    print(f"{len(failures)} FALHA(S):")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("TODOS OS TESTES OFFLINE PASSARAM")
