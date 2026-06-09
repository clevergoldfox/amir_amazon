"""Catálogo local (products.json) — resolve nome/url/categoria por ml_item_id."""
from __future__ import annotations

import json
from pathlib import Path

from .models import ProductInput


def load_catalog(path: str | Path) -> list[ProductInput]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [ProductInput(**row) for row in data]


def lookup_product(catalog: list[ProductInput], ml_item_id: str) -> ProductInput | None:
    for product in catalog:
        if product.ml_item_id == ml_item_id:
            return product
    return None


def enrich_product(product: ProductInput, catalog: list[ProductInput]) -> ProductInput:
    """Preenche campos ausentes a partir do catálogo (ex.: product_name no run-one)."""
    match = lookup_product(catalog, product.ml_item_id)
    if not match:
        return product
    return ProductInput(
        ml_item_id=product.ml_item_id,
        url=product.url or match.url,
        category=product.category or match.category,
        product_name=product.product_name or match.product_name,
    )


def resolve_product_name(
    *,
    product: ProductInput,
    catalog: list[ProductInput] | None = None,
    existing_name: str | None = None,
) -> str | None:
    """Nome explícito > catálogo > valor já gravado no banco."""
    if product.product_name:
        return product.product_name
    if catalog:
        match = lookup_product(catalog, product.ml_item_id)
        if match and match.product_name:
            return match.product_name
    return existing_name
