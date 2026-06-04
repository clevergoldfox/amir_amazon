"""Modelos pydantic para a resenha normalizada que vai para o Supabase.

O JSON bruto do actor Apify tem formato desconhecido até a validação (§5);
por isso a normalização (normalize.py) é tolerante a aliases de campo e o
modelo abaixo representa apenas a forma JÁ normalizada e validada.
"""
from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field, field_validator


class NormalizedReview(BaseModel):
    """Uma resenha pronta para upsert na tabela `reviews`.

    Sem nome de autor (LGPD §3/§6.2) — apenas `author_hash` opcional.
    """

    ml_item_id: str
    category: str
    dedup_key: str
    rating: int | None = None
    title: str | None = None
    review_text: str
    review_date: date | None = None
    verified_purchase: bool | None = None
    helpful_count: int | None = None
    author_hash: str | None = None

    @field_validator("rating")
    @classmethod
    def _rating_range(cls, v: int | None) -> int | None:
        if v is None:
            return None
        if not 1 <= v <= 5:
            # Fora de 1..5 é tratado como ausente em vez de derrubar a linha.
            return None
        return v

    @field_validator("review_text")
    @classmethod
    def _text_non_empty(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("review_text vazio")
        return v

    def to_row(self, product_id: str) -> dict:
        """Converte para o dict de inserção (chaves = colunas do Postgres)."""
        return {
            "product_id": product_id,
            "ml_item_id": self.ml_item_id,
            "category": self.category,
            "dedup_key": self.dedup_key,
            "rating": self.rating,
            "title": self.title,
            "review_text": self.review_text,
            "review_date": self.review_date.isoformat() if self.review_date else None,
            "verified_purchase": self.verified_purchase,
            "helpful_count": self.helpful_count,
            "author_hash": self.author_hash,
        }


class ProductInput(BaseModel):
    """Produto de entrada (do arquivo products.json fornecido pela cliente)."""

    ml_item_id: str = Field(..., description="ex.: MLB25683624")
    url: str
    category: str
    product_name: str | None = None

    @field_validator("category")
    @classmethod
    def _valid_category(cls, v: str) -> str:
        allowed = {"creatina", "whey-protein", "vitamina-d", "magnesio", "omega-3"}
        if v not in allowed:
            raise ValueError(f"category '{v}' inválida; use um de {sorted(allowed)}")
        return v
