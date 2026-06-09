"""Camada de banco (Supabase / Postgres via supabase-py).

Usa a chave service_role (servidor) — HANDOFF §4. Escritas são idempotentes:
  - products: upsert por ml_item_id (unique).
  - reviews:  upsert por dedup_key (unique) -> on conflict do update (§7).
  - collection_runs: registro de estado para resume e transparência na demo.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from supabase import Client, create_client

from .models import NormalizedReview

log = logging.getLogger("pipeline.db")

# Tamanho do lote de upsert de reviews (evita payloads gigantes num só request).
_BATCH = 500


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, url: str, service_role_key: str):
        self._client: Client = create_client(url, service_role_key)

    # --- products -----------------------------------------------------------
    def get_product_name(self, ml_item_id: str) -> str | None:
        res = (
            self._client.table("products")
            .select("product_name")
            .eq("ml_item_id", ml_item_id)
            .limit(1)
            .execute()
        )
        if not res.data:
            return None
        return res.data[0].get("product_name")

    def upsert_product(
        self, *, ml_item_id: str, url: str, category: str, product_name: str | None
    ) -> str:
        """Cria/atualiza o produto e retorna seu id (uuid).

        Nunca apaga um product_name já gravado quando o caller envia None.
        """
        name = product_name
        if not name:
            name = self.get_product_name(ml_item_id)
        payload = {
            "ml_item_id": ml_item_id,
            "url": url,
            "category": category,
            "product_name": name,
            "updated_at": _now_iso(),
        }
        res = (
            self._client.table("products")
            .upsert(payload, on_conflict="ml_item_id")
            .execute()
        )
        return res.data[0]["id"]

    def set_product_reviews_count(self, product_id: str, count: int) -> None:
        (
            self._client.table("products")
            .update({"reviews_count": count, "updated_at": _now_iso()})
            .eq("id", product_id)
            .execute()
        )

    def count_reviews(self, product_id: str) -> int:
        res = (
            self._client.table("reviews")
            .select("id", count="exact")
            .eq("product_id", product_id)
            .execute()
        )
        return res.count or 0

    # --- reviews ------------------------------------------------------------
    def upsert_reviews(
        self, product_id: str, reviews: list[NormalizedReview]
    ) -> int:
        """Upsert em lote por dedup_key. Retorna o número de linhas enviadas.

        on_conflict=dedup_key => re-rodar o mesmo produto nunca duplica (§3/§7).
        ignore_duplicates=False => atualiza colunas (ex.: helpful_count) em
        resenhas já vistas.
        """
        rows = [r.to_row(product_id) for r in reviews]
        sent = 0
        for i in range(0, len(rows), _BATCH):
            chunk = rows[i : i + _BATCH]
            (
                self._client.table("reviews")
                .upsert(chunk, on_conflict="dedup_key", ignore_duplicates=False)
                .execute()
            )
            sent += len(chunk)
        return sent

    # --- collection_runs ----------------------------------------------------
    def start_run(self, *, product_id: str, ml_item_id: str) -> str:
        res = (
            self._client.table("collection_runs")
            .insert(
                {
                    "product_id": product_id,
                    "ml_item_id": ml_item_id,
                    "status": "running",
                }
            )
            .execute()
        )
        return res.data[0]["id"]

    def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        apify_run_id: str | None = None,
        reviews_fetched: int = 0,
        reviews_upserted: int = 0,
        slice_info: dict | None = None,
        error: str | None = None,
    ) -> None:
        (
            self._client.table("collection_runs")
            .update(
                {
                    "status": status,
                    "apify_run_id": apify_run_id,
                    "reviews_fetched": reviews_fetched,
                    "reviews_upserted": reviews_upserted,
                    "slice_info": slice_info,
                    "error": error,
                    "finished_at": _now_iso(),
                }
            )
            .eq("id", run_id)
            .execute()
        )

    def product_succeeded(self, ml_item_id: str) -> bool:
        """True se já há um run 'succeeded' para este produto (resume, §8)."""
        res = (
            self._client.table("collection_runs")
            .select("id")
            .eq("ml_item_id", ml_item_id)
            .eq("status", "succeeded")
            .limit(1)
            .execute()
        )
        return bool(res.data)
