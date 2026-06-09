#!/usr/bin/env python3
"""CLI da pipeline de coleta — Fase 1 (Mercado Livre -> Supabase).

Comandos:
  python run.py check
      Valida o .env (token real? service_role? cap correto?) sem chamar a rede.

  python run.py validate --actor <ACTOR_ID> [--url <URL>] [--item-id MLB...] [--limit 200]
      Validação obrigatória (§5) no produto de teste. NÃO escreve no Supabase.
      Salva o relatório em validation_output/.

  python run.py run-one --item-id MLB25683624 --url <URL> --category creatina [--name "..."]
      Coleta um único produto de ponta a ponta (use após a validação).

  python run.py run-all [--products products.json] [--no-resume]
      Coleta os 15 produtos do arquivo de configuração, com resume.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

DEFAULT_TEST_URL = "https://www.mercadolivre.com.br/p/MLB25683624"
DEFAULT_TEST_ITEM = "MLB25683624"


def _force_utf8_output() -> None:
    """Evita UnicodeEncodeError no console Windows (cp932/cp1252) com texto PT."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _load_products(path: str) -> list:
    from src.products import load_catalog

    return load_catalog(path)


def cmd_check(_args) -> int:
    from src.config import ConfigError, load_settings

    try:
        s = load_settings(require_actor=False)
    except ConfigError as e:
        print(f"[BLOQUEADO] {e}")
        return 1
    print("[OK] Credenciais carregadas e validadas.")
    print(f"  Supabase URL        : {s.supabase_url}")
    print(f"  Apify token         : ...{s.apify_token[-6:]} (presente)")
    print(f"  Actor ID            : {s.apify_actor_id or '(vazio — defina após a validação §5)'}")
    print(f"  Max reviews/produto : {s.max_reviews_per_product}")
    print(f"  Dedup ID field      : {s.actor_review_id_field or '(hash de fallback)'}")
    return 0


def cmd_validate(args) -> int:
    from src.config import ConfigError, load_settings
    from src.validate import format_report, validate_actor

    try:
        settings = load_settings(require_actor=False)
    except ConfigError as e:
        print(f"[BLOQUEADO] {e}")
        return 1

    report = validate_actor(
        settings,
        actor_id=args.actor,
        product_url=args.url,
        ml_item_id=args.item_id,
        sample_limit=args.limit,
    )
    out_dir = Path("validation_output")
    out_dir.mkdir(exist_ok=True)
    safe_actor = args.actor.replace("/", "_").replace("~", "_")
    out_file = out_dir / f"validation_{safe_actor}.json"
    out_file.write_text(format_report(report), encoding="utf-8")

    print(format_report(report))
    print(f"\nRelatório salvo em {out_file}")
    print(f"\n>>> Recomendação de dedup: {report['recommended_dedup']}")
    return 0


def cmd_run_one(args) -> int:
    from src.apify_client import ApifyClient
    from src.config import ConfigError, load_settings
    from src.db import Database
    from src.models import ProductInput
    from src.pipeline import collect_product

    try:
        settings = load_settings(require_actor=True)
    except ConfigError as e:
        print(f"[BLOQUEADO] {e}")
        return 1

    from src.products import enrich_product, load_catalog

    product = ProductInput(
        ml_item_id=args.item_id, url=args.url, category=args.category, product_name=args.name
    )
    catalog_path = Path("products.json")
    catalog = load_catalog(catalog_path) if catalog_path.exists() else []
    product = enrich_product(product, catalog)

    db = Database(settings.supabase_url, settings.supabase_service_role_key)
    with ApifyClient(settings.apify_token) as apify:
        result = collect_product(
            settings=settings,
            apify=apify,
            db=db,
            product=product,
            resume=not args.no_resume,
            catalog=catalog,
        )
    print(f"\nResultado: {result}")
    return 0 if result.status in ("succeeded", "skipped") else 1


def cmd_run_all(args) -> int:
    from src.config import ConfigError, load_settings
    from src.pipeline import collect_all

    try:
        settings = load_settings(require_actor=True)
    except ConfigError as e:
        print(f"[BLOQUEADO] {e}")
        return 1

    products = _load_products(args.products)
    print(f"Carregados {len(products)} produtos de {args.products}")
    results = collect_all(settings=settings, products=products, resume=not args.no_resume)

    print("\n=== Resumo ===")
    for r in results:
        extra = f" ({r.error})" if r.error else f" fetched={r.fetched} upserted={r.upserted}"
        print(f"  {r.ml_item_id:>16}  {r.status:<10}{extra}")
    failed = [r for r in results if r.status == "failed"]
    return 1 if failed else 0


def main() -> int:
    _force_utf8_output()
    _setup_logging()
    parser = argparse.ArgumentParser(description="Pipeline de coleta Fase 1 (ML -> Supabase)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("check", help="Valida .env sem chamar a rede")

    pv = sub.add_parser("validate", help="Validação obrigatória do actor (§5)")
    pv.add_argument("--actor", required=True, help="ID do actor Apify candidato")
    pv.add_argument("--url", default=DEFAULT_TEST_URL)
    pv.add_argument("--item-id", default=DEFAULT_TEST_ITEM)
    pv.add_argument("--limit", type=int, default=200)

    p1 = sub.add_parser("run-one", help="Coleta um produto")
    p1.add_argument("--item-id", required=True)
    p1.add_argument("--url", required=True)
    p1.add_argument("--category", required=True)
    p1.add_argument("--name", default=None)
    p1.add_argument("--no-resume", action="store_true")

    pa = sub.add_parser("run-all", help="Coleta os 15 produtos")
    pa.add_argument("--products", default="products.json")
    pa.add_argument("--no-resume", action="store_true")

    args = parser.parse_args()
    return {
        "check": cmd_check,
        "validate": cmd_validate,
        "run-one": cmd_run_one,
        "run-all": cmd_run_all,
    }[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
