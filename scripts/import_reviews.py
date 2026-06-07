#!/usr/bin/env python3
"""Importa resenhas manuais (JSON ou CSV) para o Supabase no mesmo formato da pipeline.

Uso:
  python scripts/import_reviews.py --file reviews_mlb23928026.json --item-id MLB23928026

O produto (url, category, nome) é lido de products.json quando disponível.
Reutiliza normalize.py + upsert idempotente por dedup_key.
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import ConfigError, load_settings  # noqa: E402
from src.db import Database  # noqa: E402
from src.models import ProductInput  # noqa: E402
from src.normalize import normalize_item  # noqa: E402

log = logging.getLogger("pipeline.import")

CSV_FIELDS = ("id", "rating", "content", "date_str", "title", "likes")


def _load_product(item_id: str, products_path: Path) -> ProductInput | None:
    if not products_path.exists():
        return None
    data = json.loads(products_path.read_text(encoding="utf-8"))
    for row in data:
        if row.get("ml_item_id") == item_id:
            return ProductInput(**row)
    return None


def _load_items(path: Path) -> list[dict]:
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            return [dict(row) for row in reader]
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "items" in data:
        data = data["items"]
    if not isinstance(data, list):
        raise ValueError("JSON deve ser uma lista de resenhas ou { \"items\": [...] }")
    return data


def import_reviews(
    *,
    file_path: Path,
    item_id: str,
    category: str | None,
    url: str | None,
    product_name: str | None,
    review_id_field: str,
) -> dict:
    settings = load_settings(require_actor=False)
    db = Database(settings.supabase_url, settings.supabase_service_role_key)

    product = _load_product(item_id, ROOT / "products.json")
    cat = category or (product.category if product else None)
    prod_url = url or (product.url if product else f"https://www.mercadolivre.com.br/p/{item_id}")
    name = product_name if product_name is not None else (product.product_name if product else None)
    if not cat:
        raise ConfigError("Informe --category ou inclua o produto em products.json")

    raw_items = _load_items(file_path)
    reviews = []
    skipped = 0
    seen: set[str] = set()
    for item in raw_items:
        # Normaliza aliases CSV -> formato esperado pelo normalizador.
        row = dict(item)
        if "likes" in row and "helpful_count" not in row:
            row["helpful_count"] = row["likes"]
        try:
            r = normalize_item(
                row,
                ml_item_id=item_id,
                category=cat,
                review_id_field=review_id_field,
            )
        except ValueError:
            skipped += 1
            continue
        if r.dedup_key in seen:
            continue
        seen.add(r.dedup_key)
        reviews.append(r)

    product_id = db.upsert_product(
        ml_item_id=item_id, url=prod_url, category=cat, product_name=name
    )
    run_id = db.start_run(product_id=product_id, ml_item_id=item_id)
    upserted = db.upsert_reviews(product_id, reviews) if reviews else 0
    total = db.count_reviews(product_id)
    db.set_product_reviews_count(product_id, total)
    db.finish_run(
        run_id,
        status="succeeded",
        reviews_fetched=len(raw_items),
        reviews_upserted=upserted,
        slice_info={"unique_in_run": len(reviews), "total_in_db": total, "source": "manual_import"},
    )
    return {
        "ml_item_id": item_id,
        "raw_rows": len(raw_items),
        "normalized": len(reviews),
        "skipped": skipped,
        "upserted": upserted,
        "total_in_db": total,
    }


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    p = argparse.ArgumentParser(description="Importa resenhas manuais para o Supabase")
    p.add_argument("--file", required=True, help="Arquivo JSON ou CSV com resenhas")
    p.add_argument("--item-id", required=True, help="ex.: MLB23928026")
    p.add_argument("--category", default=None, help="omega-3, creatina, ...")
    p.add_argument("--url", default=None)
    p.add_argument("--name", default=None, dest="product_name")
    p.add_argument("--review-id-field", default="id")
    args = p.parse_args()

    try:
        result = import_reviews(
            file_path=Path(args.file),
            item_id=args.item_id,
            category=args.category,
            url=args.url,
            product_name=args.product_name,
            review_id_field=args.review_id_field or "id",
        )
    except (ConfigError, ValueError, json.JSONDecodeError) as e:
        print(f"[BLOQUEADO] {e}")
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"[OK] {result['total_in_db']} resenhas no banco para {result['ml_item_id']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
