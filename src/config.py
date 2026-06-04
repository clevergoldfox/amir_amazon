"""Carrega e valida configuração a partir do ambiente (.env).

Inclui guardas explícitas para os bloqueadores conhecidos do HANDOFF §0:
  - tokens placeholder ("[seu token aqui]") que a cliente enviou sem preencher;
  - uso da chave anon do Supabase (não escreve sob RLS) em vez da service_role.

A ideia é falhar cedo, com uma mensagem clara, em vez de só receber um 401/403
no meio do batch e parecer falha nossa.
"""
from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


class ConfigError(RuntimeError):
    """Configuração ausente, placeholder ou inválida."""


# Marcadores de valores que a cliente colou sem preencher (HANDOFF §0).
_PLACEHOLDER_MARKERS = (
    "[seu token aqui]",
    "[sua chave aqui]",
    "seu token aqui",
    "sua chave aqui",
    "xxxxx",
    "...",
)


def _looks_like_placeholder(value: str) -> bool:
    low = value.strip().lower()
    if not low:
        return True
    return any(marker in low for marker in _PLACEHOLDER_MARKERS)


def _require(name: str) -> str:
    value = os.getenv(name, "")
    if not value.strip():
        raise ConfigError(
            f"Variável de ambiente '{name}' ausente. "
            f"Copie .env.example para .env e preencha com valores reais."
        )
    if _looks_like_placeholder(value):
        raise ConfigError(
            f"'{name}' ainda contém um valor placeholder ({value!r}). "
            f"Aguardando a credencial real (HANDOFF §0)."
        )
    return value.strip()


def _supabase_role(jwt: str) -> str | None:
    """Extrai a claim 'role' de um JWT Supabase sem validar assinatura.

    Usado apenas para distinguir anon de service_role e dar um erro útil.
    """
    try:
        payload_b64 = jwt.split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)  # padding base64url
        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
        role = payload.get("role")
        return str(role) if role is not None else None
    except Exception:
        return None


@dataclass(frozen=True)
class Settings:
    apify_token: str
    apify_actor_id: str
    supabase_url: str
    supabase_service_role_key: str
    max_reviews_per_product: int
    review_sort: str
    actor_review_id_field: str | None
    actor_run_timeout_seconds: int
    ml_domain: str


def load_settings(*, require_actor: bool = True) -> Settings:
    """Carrega e valida as configurações.

    require_actor=False permite carregar antes de a validação (§5) definir o
    APIFY_ACTOR_ID — útil para comandos que não disparam o actor.
    """
    apify_token = _require("APIFY_TOKEN")

    actor_id = os.getenv("APIFY_ACTOR_ID", "").strip()
    if require_actor and not actor_id:
        raise ConfigError(
            "APIFY_ACTOR_ID não definido. Rode a validação (§5) para escolher "
            "o actor de resenhas do Mercado Livre e preencha .env."
        )

    supabase_url = _require("SUPABASE_URL")
    service_key = _require("SUPABASE_SERVICE_ROLE_KEY")

    # Guarda anti-anon (HANDOFF §0.2 / §4): a anon não escreve sob RLS.
    # Formato novo do Supabase: sb_publishable_* (leitura) vs sb_secret_* (escrita).
    if service_key.startswith("sb_publishable_"):
        raise ConfigError(
            "A chave Supabase fornecida é uma 'publishable' (sb_publishable_*), "
            "que não escreve sob RLS. É necessária a secret (sb_secret_*) ou a "
            "service_role (HANDOFF §0.2/§4)."
        )
    # Formato antigo (JWT): rejeita role=anon. A sb_secret_* não é JWT -> ignora.
    role = _supabase_role(service_key)
    if role == "anon":
        raise ConfigError(
            "A chave Supabase fornecida é a 'anon' (role=anon), que não escreve "
            "sob RLS. É necessária a service_role (HANDOFF §0.2/§4)."
        )

    max_reviews = int(os.getenv("MAX_REVIEWS_PER_PRODUCT", "500"))
    if max_reviews > 500:
        # Cap de escopo (§6.1/§6.3). Não levantar sem rechecar custo/quota.
        raise ConfigError(
            f"MAX_REVIEWS_PER_PRODUCT={max_reviews} acima do cap de escopo (500)."
        )

    review_id_field = os.getenv("ACTOR_REVIEW_ID_FIELD", "").strip() or None

    return Settings(
        apify_token=apify_token,
        apify_actor_id=actor_id,
        supabase_url=supabase_url,
        supabase_service_role_key=service_key,
        max_reviews_per_product=max_reviews,
        review_sort=os.getenv("REVIEW_SORT", "recent").strip(),
        actor_review_id_field=review_id_field,
        actor_run_timeout_seconds=int(os.getenv("ACTOR_RUN_TIMEOUT_SECONDS", "900")),
        ml_domain=os.getenv("ML_DOMAIN", "www.mercadolivre.com.br").strip(),
    )
