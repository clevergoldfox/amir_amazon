"""Orquestração da coleta (HANDOFF §8).

Para cada produto:
  upsert products
  -> create collection_run(status=running)
  -> dispara o actor Apify (input: URL + maxReviews<=500 + sort)
  -> faz polling até SUCCEEDED/FAILED (timeout + retry/backoff)
  -> busca itens do dataset (JSON)
  -> normaliza (mapeia campos, calcula dedup_key + author_hash, DESCARTA o nome)
  -> upsert em lote em reviews (on conflict do update)
  -> atualiza collection_run(status, counts) + products.reviews_count

Política de erro (§8): falha de um produto NÃO derruba o batch — marca
'partial'/'failed', loga, e segue para o próximo.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from .apify_client import ApifyClient, ApifyError
from .config import Settings
from .db import Database
from .models import ProductInput
from .normalize import normalize_item
from .products import resolve_product_name

log = logging.getLogger("pipeline")


@dataclass
class ProductResult:
    ml_item_id: str
    status: str  # succeeded | partial | failed | skipped
    fetched: int = 0
    upserted: int = 0
    error: str | None = None


def build_actor_input(settings: Settings, product: ProductInput) -> dict:
    """Monta o input do actor escolhido na validação §5.

    Actor: saswave~mercadolibre-reviews-scraper
    Input confirmado: {domain, skus[], max_reviews_per_product, order}.
    max_reviews_per_product = 0 significa "sem limite" no actor; por isso o cap
    de escopo (≤500) é sempre enviado explicitamente.
    """
    return {
        "domain": settings.ml_domain,
        "skus": [product.ml_item_id],
        "max_reviews_per_product": settings.max_reviews_per_product,
        "order": "dateCreated" if settings.review_sort == "recent" else settings.review_sort,
    }


def collect_product(
    *,
    settings: Settings,
    apify: ApifyClient,
    db: Database,
    product: ProductInput,
    resume: bool = True,
    catalog: list[ProductInput] | None = None,
) -> ProductResult:
    """Coleta um único produto de ponta a ponta. Não levanta — retorna estado."""
    ml = product.ml_item_id

    if resume and db.product_succeeded(ml):
        log.info("[%s] já concluído anteriormente — pulando (resume)", ml)
        return ProductResult(ml, "skipped")

    product_name = resolve_product_name(
        product=product,
        catalog=catalog,
        existing_name=db.get_product_name(ml),
    )
    product_id = db.upsert_product(
        ml_item_id=ml,
        url=product.url,
        category=product.category,
        product_name=product_name,
    )
    run_id = db.start_run(product_id=product_id, ml_item_id=ml)
    apify_run_id = None

    try:
        run_input = build_actor_input(settings, product)
        apify_run_id = apify.start_run(settings.apify_actor_id, run_input)
        run_data = apify.wait_for_run(
            apify_run_id, timeout_seconds=settings.actor_run_timeout_seconds
        )

        status = run_data.get("status")
        dataset_id = run_data.get("defaultDatasetId")
        if status != "SUCCEEDED" or not dataset_id:
            raise ApifyError(f"run não bem-sucedido: status={status}")

        # Normaliza itens; pula os sem texto. Dedup local protege o on-conflict.
        reviews = []
        fetched = 0
        seen_keys: set[str] = set()
        for item in apify.iter_dataset_items(
            dataset_id, limit=settings.max_reviews_per_product
        ):
            fetched += 1
            try:
                r = normalize_item(
                    item,
                    ml_item_id=ml,
                    category=product.category,
                    review_id_field=settings.actor_review_id_field,
                )
            except ValueError:
                continue
            if r.dedup_key in seen_keys:
                continue
            seen_keys.add(r.dedup_key)
            reviews.append(r)

        upserted = db.upsert_reviews(product_id, reviews) if reviews else 0
        total = db.count_reviews(product_id)
        db.set_product_reviews_count(product_id, total)

        db.finish_run(
            run_id,
            status="succeeded",
            apify_run_id=apify_run_id,
            reviews_fetched=fetched,
            reviews_upserted=upserted,
            slice_info={"unique_in_run": len(reviews), "total_in_db": total},
        )
        log.info(
            "[%s] OK — fetched=%d, upserted=%d, total_db=%d",
            ml, fetched, upserted, total,
        )
        return ProductResult(ml, "succeeded", fetched, upserted)

    except Exception as exc:  # noqa: BLE001 — falha de um produto não derruba o batch
        log.exception("[%s] falhou: %s", ml, exc)
        db.finish_run(
            run_id,
            status="failed",
            apify_run_id=apify_run_id,
            error=str(exc)[:1000],
        )
        return ProductResult(ml, "failed", error=str(exc))


def collect_all(
    *,
    settings: Settings,
    products: list[ProductInput],
    resume: bool = True,
) -> list[ProductResult]:
    """Roda a coleta sobre a lista de produtos, com resume + isolamento de erro."""
    db = Database(settings.supabase_url, settings.supabase_service_role_key)
    results: list[ProductResult] = []
    with ApifyClient(settings.apify_token) as apify:
        for i, product in enumerate(products, 1):
            log.info("=== (%d/%d) %s [%s] ===", i, len(products), product.ml_item_id, product.category)
            results.append(
                collect_product(
                    settings=settings,
                    apify=apify,
                    db=db,
                    product=product,
                    resume=resume,
                    catalog=products,
                )
            )
    return results
