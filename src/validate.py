"""Validação obrigatória do actor (HANDOFF §5) — roda ANTES de construir o batch.

Roda um actor candidato no produto de teste (MLB25683624) e reporta:
  - se retorna texto, rating (1–5), data, título limpos;
  - candidatos a ID estável de resenha (decide o dedup_key, §7);
  - se há campo de compra verificada (ML costuma não ter — tratar como nullable);
  - contagem real de resenhas coletadas vs. a exibida na página;
  - custo/tempo aproximados do run.

NÃO escreve no Supabase. Apenas dispara o actor e analisa o dataset.
A saída orienta o preenchimento de ACTOR_ID / ACTOR_REVIEW_ID_FIELD no .env.
"""
from __future__ import annotations

import json
import logging
from collections import Counter

from .apify_client import ApifyClient
from .config import Settings
from .normalize import (
    _AUTHOR_KEYS,
    _DATE_KEYS,
    _RATING_KEYS,
    _TEXT_KEYS,
    _TITLE_KEYS,
    _VERIFIED_KEYS,
    normalize_item,
)

log = logging.getLogger("pipeline.validate")

# Chaves cujo nome sugere um ID estável de resenha (§5/§6.2).
_ID_HINTS = ("review_id", "id", "reviewId", "idResenha", "opinion_id", "uuid")


def build_validation_input(
    actor_id: str, *, product_url: str, ml_item_id: str, domain: str, limit: int, sort: str
) -> dict:
    """Monta o input conforme o schema do actor candidato (§5).

    Os dois candidatos de resenhas do ML usam formatos diferentes:
      - saswave~mercadolibre-reviews-scraper: {domain, skus[], max_reviews_per_product}
      - easyapi~mercadolibre-reviews-scraper: {productUrls[], maxItems}
    Para outros actores, cai num input genérico tolerante.
    """
    name = actor_id.split("/")[-1].split("~")[-1]
    if "saswave" in actor_id or name == "mercadolibre-reviews-scraper" and "saswave" in actor_id:
        return {
            "domain": domain,
            "skus": [ml_item_id],
            "max_reviews_per_product": limit,
            "order": "dateCreated",
        }
    if "easyapi" in actor_id:
        return {"productUrls": [product_url], "maxItems": limit}
    # Fallback genérico (ajustar após inspecionar o schema do actor).
    return {
        "domain": domain,
        "skus": [ml_item_id],
        "productUrls": [product_url],
        "startUrls": [{"url": product_url}],
        "maxItems": limit,
        "max_reviews_per_product": limit,
        "maxReviews": limit,
        "sort": sort,
    }


def _present_key(items: list[dict], keys) -> str | None:
    for k in keys:
        if any(k in it and it[k] not in (None, "") for it in items):
            return k
    return None


def validate_actor(
    settings: Settings,
    *,
    actor_id: str,
    product_url: str,
    ml_item_id: str,
    sample_limit: int = 200,
    domain: str = "www.mercadolivre.com.br",
) -> dict:
    """Dispara o actor e retorna um relatório de validação (dict)."""
    run_input = build_validation_input(
        actor_id,
        product_url=product_url,
        ml_item_id=ml_item_id,
        domain=domain,
        limit=sample_limit,
        sort=settings.review_sort,
    )

    with ApifyClient(settings.apify_token) as apify:
        run_id = apify.start_run(actor_id, run_input)
        run = apify.wait_for_run(
            run_id, timeout_seconds=settings.actor_run_timeout_seconds
        )
        dataset_id = run.get("defaultDatasetId")
        items = (
            list(apify.iter_dataset_items(dataset_id, limit=sample_limit))
            if dataset_id
            else []
        )

    # Análise de campos.
    id_candidates = [
        k for k in _ID_HINTS
        if any(k in it and it[k] not in (None, "") for it in items)
    ]
    # Unicidade dos candidatos a ID na amostra (precisa ser único p/ ser chave).
    id_uniqueness = {}
    for k in id_candidates:
        vals = [str(it[k]) for it in items if it.get(k) not in (None, "")]
        id_uniqueness[k] = {"present": len(vals), "unique": len(set(vals))}

    field_map = {
        "review_text": _present_key(items, _TEXT_KEYS),
        "title": _present_key(items, _TITLE_KEYS),
        "rating": _present_key(items, _RATING_KEYS),
        "review_date": _present_key(items, _DATE_KEYS),
        "verified_purchase": _present_key(items, _VERIFIED_KEYS),
        "author": _present_key(items, _AUTHOR_KEYS),
    }

    # Tenta normalizar a amostra para validar o pipeline real.
    normalized_ok, rating_hist = 0, Counter()
    for it in items:
        try:
            r = normalize_item(it, ml_item_id=ml_item_id, category="creatina")
            normalized_ok += 1
            if r.rating:
                rating_hist[r.rating] += 1
        except ValueError:
            pass

    runtime_s = None
    started, finished = run.get("startedAt"), run.get("finishedAt")
    usage_usd = (run.get("usageTotalUsd") or run.get("usage", {}).get("USD"))

    report = {
        "actor_id": actor_id,
        "product_url": product_url,
        "ml_item_id": ml_item_id,
        "run_status": run.get("status"),
        "reviews_collected": len(items),
        "normalized_ok": normalized_ok,
        "field_map": field_map,
        "stable_id_candidates": id_uniqueness,
        "recommended_dedup": (
            f"usar ACTOR_REVIEW_ID_FIELD={next(iter(id_uniqueness))}"
            if id_uniqueness
            and all(v["present"] == v["unique"] for v in id_uniqueness.values())
            else "sem ID estável único -> usar hash de fallback (deixe ACTOR_REVIEW_ID_FIELD vazio)"
        ),
        "verified_purchase_present": field_map["verified_purchase"] is not None,
        "rating_histogram": dict(sorted(rating_hist.items())),
        "estimated_cost_usd": usage_usd,
        "runtime": {"startedAt": started, "finishedAt": finished},
        "sample_item": items[0] if items else None,
    }
    return report


def format_report(report: dict) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, default=str)
