-- ============================================================================
-- Fase 1 — Esquema de coleta de resenhas (Mercado Livre -> Supabase/Postgres)
-- Referência: HANDOFF §7. Idempotente: pode ser re-executado com segurança.
--
-- Como aplicar:
--   - Painel Supabase: SQL Editor -> cole este arquivo -> Run; OU
--   - psql "$SUPABASE_DB_URL" -f sql/001_init.sql
-- ============================================================================

-- gen_random_uuid() vem da extensão pgcrypto (já habilitada no Supabase).
create extension if not exists pgcrypto;

-- ---------------------------------------------------------------------------
-- products: um produto do Mercado Livre, organizado por categoria.
-- ---------------------------------------------------------------------------
create table if not exists products (
  id              uuid primary key default gen_random_uuid(),
  ml_item_id      text unique not null,        -- ex.: MLB25683624
  url             text not null,
  product_name    text,
  category        text not null,               -- creatina | whey-protein | vitamina-d | magnesio | omega-3
  reviews_count   int  not null default 0,     -- coletadas (preenchido pela pipeline)
  efficacy_score  numeric,                     -- FASE 2 (null agora)
  ranking         int,                         -- FASE 2
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

-- Restringe categoria aos 5 valores de escopo (§3). Idempotente.
do $$
begin
  if not exists (
    select 1 from pg_constraint where conname = 'products_category_chk'
  ) then
    alter table products add constraint products_category_chk
      check (category in ('creatina','whey-protein','vitamina-d','magnesio','omega-3'));
  end if;
end $$;

-- ---------------------------------------------------------------------------
-- reviews: uma linha por resenha; pronta para a IA da Fase 2 classificar.
-- LGPD: NÃO armazenamos o nome do autor — apenas author_hash anonimizado.
-- ---------------------------------------------------------------------------
create table if not exists reviews (
  id                uuid primary key default gen_random_uuid(),
  product_id        uuid references products(id) on delete cascade,
  ml_item_id        text not null,             -- desnormalizado para filtro no painel
  category          text not null,             -- desnormalizado para filtro no painel
  dedup_key         text unique not null,      -- review_id estável OU hash(ml_item_id|date|rating|text)
  rating            int,                       -- 1..5
  title             text,
  review_text       text not null,
  review_date       date,
  verified_purchase boolean,                   -- nullable (confirmar na validação §5)
  helpful_count     int,
  author_hash       text,                      -- anonimizado; NUNCA o nome (LGPD)
  collected_at      timestamptz not null default now(),
  -- FASE 2 (IA) — colunas reservadas, preenchidas depois:
  efficacy_label    text,                      -- KEEP | GENERIC | EXCLUDE
  efficacy_score    numeric,
  efficacy_tags     text[],
  constraint reviews_rating_chk check (rating is null or rating between 1 and 5)
);

create index if not exists reviews_product_id_idx on reviews (product_id);
create index if not exists reviews_category_idx   on reviews (category);
create index if not exists reviews_ml_item_id_idx on reviews (ml_item_id);

-- ---------------------------------------------------------------------------
-- collection_runs: estado de execução para resume e transparência na demo.
-- ---------------------------------------------------------------------------
create table if not exists collection_runs (
  id               uuid primary key default gen_random_uuid(),
  product_id       uuid references products(id),
  ml_item_id       text,
  apify_run_id     text,
  status           text,                       -- pending | running | succeeded | failed | partial
  reviews_fetched  int not null default 0,
  reviews_upserted int not null default 0,
  slice_info       jsonb,
  error            text,
  started_at       timestamptz not null default now(),
  finished_at      timestamptz
);

create index if not exists collection_runs_product_id_idx on collection_runs (product_id);
create index if not exists collection_runs_status_idx     on collection_runs (status);
