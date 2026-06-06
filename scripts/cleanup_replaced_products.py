#!/usr/bin/env python3
"""Remove produtos substituídos do Supabase (reviews em cascade)."""
from __future__ import annotations

import os
import sys

from dotenv import load_dotenv
from supabase import create_client

load_dotenv()

REMOVED = (
    "MLB27290865",  # creatina Espartanos (29 resenhas)
    "MLB52132125",  # whey Canibal (45)
    "MLB51980098",  # magnesio Nutrify bisglicinato (27)
    "MLB40551143",  # magnesio Nutrify inositol (307)
    "MLB28026507",  # omega Now Foods (14)
)


def main() -> int:
    url = os.environ["SUPABASE_URL"]
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    db = create_client(url, key)
    for ml_id in REMOVED:
        res = db.table("products").select("id").eq("ml_item_id", ml_id).execute()
        if not res.data:
            print(f"[skip] {ml_id} — não encontrado")
            continue
        pid = res.data[0]["id"]
        db.table("collection_runs").delete().eq("product_id", pid).execute()
        db.table("products").delete().eq("id", pid).execute()
        print(f"[ok] removido {ml_id} (product_id={pid})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
