#!/usr/bin/env python3
"""Aplica a migração de esquema (sql/001_init.sql) no Postgres do Supabase.

DDL não passa pela data-API (PostgREST); por isso usamos conexão Postgres direta.
A migração é idempotente (`create table if not exists`), então re-rodar é seguro.

Requer a variável de ambiente SUPABASE_DB_URL (string de conexão do projeto):
  Painel Supabase → Settings → Database → Connection string → URI
  Formato: postgresql://postgres.<ref>:<senha>@<host>.pooler.supabase.com:5432/postgres

Uso:
  .venv/Scripts/python.exe apply_migration.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

MIGRATION = Path(__file__).parent / "sql" / "001_init.sql"
EXPECTED_TABLES = {"products", "reviews", "collection_runs"}


def main() -> int:
    db_url = os.getenv("SUPABASE_DB_URL", "").strip()
    if not db_url:
        print(
            "[BLOQUEADO] SUPABASE_DB_URL ausente.\n"
            "  Pegue em: Supabase → Settings → Database → Connection string → URI\n"
            "  e adicione ao .env (NÃO faça commit — já está no .gitignore)."
        )
        return 1
    if "[" in db_url or "your-password" in db_url.lower():
        print("[BLOQUEADO] SUPABASE_DB_URL ainda tem placeholder de senha. Preencha a senha real.")
        return 1

    sql = MIGRATION.read_text(encoding="utf-8")

    import psycopg2

    print(f"Conectando ao Postgres do Supabase e aplicando {MIGRATION.name} ...")
    conn = psycopg2.connect(db_url)
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql)  # protocolo simples executa todos os statements do arquivo
            cur.execute(
                "select table_name from information_schema.tables "
                "where table_schema = 'public' order by table_name"
            )
            tables = {r[0] for r in cur.fetchall()}
    finally:
        conn.close()

    missing = EXPECTED_TABLES - tables
    print("Tabelas em 'public':", ", ".join(sorted(tables)) or "(nenhuma)")
    if missing:
        print(f"[FALHA] Tabelas esperadas ausentes: {sorted(missing)}")
        return 1
    print("[OK] Esquema aplicado — products, reviews, collection_runs presentes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
