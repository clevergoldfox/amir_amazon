# Developer Handoff — Phase 1: Review Collection Pipeline
### Mercado Livre Brasil → Supabase

> **Audience:** internal dev team picking up this engagement.
> **Read sections 0–3 before touching any code.** They contain decisions and
> constraints that are not obvious and that have already cost negotiation time.

| | |
|---|---|
| **Client** | Rita Bouvier (founder, SparkleIQ / EthosCarat) — non-technical |
| **Platform** | Workana (contract + payment in escrow) |
| **Fee** | US$ 250 fixed, 50% upfront / 50% after live Supabase demo |
| **Timeline** | A few days after access is granted |
| **Phase** | 1 of N — **collection only** |
| **Source** | Mercado Livre Brasil (NOT Amazon — see §2) |
| **Comms language** | Portuguese with client; English internally |

---

## 0. Current status & blockers (do not start until cleared)

The project is contracted in principle but **not yet startable**. Three gates:

1. **Real credentials.** The client emailed *placeholder* values
   (`apify_api_[seu token aqui]`, `eyJhbGci...[sua chave aqui]`). She pasted a
   template without filling it in. The Supabase **project URL** and the **test
   product URL** are real; the two secrets are not. Real values pending.
2. **Supabase write access.** The key sent was the **anon key**, which cannot
   write under default Row-Level Security. We need a **project member invite**
   (preferred) or the **`service_role`** key (full access). See §4.
3. **Escrow funded.** Confirm the Phase-1 milestone shows **funded in the
   Workana panel** before running the full batch. A bank receipt (boleto)
   screenshot the client sent earlier is *not* proof of escrow funding.

**Do not accept the Anthropic API key** — it has no use in Phase 1 and is a
Phase-2 secret. Decline it if it appears.

The **single-product validation run** (§5) may proceed as goodwill once a real
Apify token exists, even before escrow; the **15-product batch** must not.

---

## 1. Business context (why this exists)

Rita is building a consumer web product that ranks health supplements by
**perceived efficacy**, derived from real buyer reviews. The differentiator is
an AI layer that keeps reviews describing a *physical result* ("more energy",
"bloodwork improved") and discards noise about delivery, packaging, and price,
then scores and ranks products. The full product (future phases) includes AI
classification, a Next.js site with search + Top-3 ranking, subscriptions
(Stripe / Mercado Pago), an admin panel, and documentation.

**Phase 1 is only the data-collection plumbing.** It proves the pipeline can
pull reviews for a product and land them, structured, in a database — ready for
the Phase-2 AI to classify. Phase 1 produces **no ranking and no efficacy
score**; those are Phase 2. This distinction must stay clear with the client
(see §9).

---

## 2. Source decision: Mercado Livre, not Amazon

The original brief specified Amazon Brasil by ASIN. We pivoted to Mercado Livre
(client-initiated, we agreed) for one decisive reason:

- **Amazon locked reviews behind login around Nov 2024.** Without an
  authenticated session, an Amazon product page exposes only ~3–8 reviews.
  Going deeper requires running with a logged-in Amazon cookie — against
  Amazon's ToS, risks account bans, and is fragile. This made "collect all
  reviews" unachievable and the volume unreliable.
- **Mercado Livre reviews are public, no login**, with higher volume.

**Carryover caution:** the displayed review count on ML is not necessarily the
paginable count (same lesson as Amazon — "total shown ≠ total accessible").
Also, ML's huge headline numbers can conflate *seller* reputation reviews with
*product* reviews; product opinions ("opiniões do produto") are usually far
fewer. The validation step (§5) establishes the real number.

Input changes from Amazon ASIN to **ML product URL / item id** (e.g.
`https://www.mercadolivre.com.br/p/MLB25683624`). Architecture is otherwise
unchanged.

---

## 3. Locked scope (what US$ 250 covers)

**In scope:**
- Source: **Mercado Livre Brasil**, public reviews.
- **15 products** = 5 categories × 3 products. Categories:
  `creatina`, `whey-protein`, `vitamina-d`, `magnesio`, `omega-3`.
  Input by **product URL** supplied by the client.
- Collect all publicly available reviews per product, **capped at ~500/product**
  (the client also stated a "minimum 200" — see risk in §6.1; we do **not**
  guarantee a floor).
- Store in **Supabase (Postgres)**, organized by **product and category**.
- **Idempotent writes** — re-running a product never duplicates.
- **Resume after interruption**, error handling, logging.
- **LGPD: do not store author names** — anonymize from Phase 1.
- Deliverables: source code, scripts, configs, **documented schema** (README).
- 7 days of post-delivery support for in-scope fixes.

**Out of scope (→ Phase 2):**
- Self-service panel (client adds products/URLs herself, auto-trigger).
- AI classification (efficacy KEEP/GENERIC/EXCLUDE, 0–10 score).
- Next.js site, search, Top-3 ranking UI.
- Subscriptions (Stripe / Mercado Pago).

The Phase-1 schema **reserves columns** for the Phase-2 AI to fill (see §7).

---

## 4. Credentials & security protocol

- **Never** paste secrets in chat/email. Receive via member invite or
  one-time-secret (e.g. onetimesecret.com).
- **Apify:** prefer a **dedicated, scoped API token** the client can revoke —
  not full account access.
- **Supabase write path:** the anon key won't insert under default RLS. Use:
  - **Member invite** (preferred): we get dashboard access, set up the schema,
    and use the server key ourselves; **or**
  - **`service_role` key** via one-time-secret. It bypasses RLS = full DB
    access. If used, it lives **server-side only**, in env vars, **never in
    git**, and the client rotates it after the demo.
- **Money stays in Workana escrow.** Secrets may move off-platform; funds must
  not. Do not take payment off-platform.
- **Anthropic key:** not now. Phase 2 only.

---

## 5. Mandatory first step — actor validation

Before building anything, run 1–2 candidate ML review actors on the test
product (`MLB25683624`) and confirm:

- [ ] Returns clean **text, rating (1–5), date, title**.
- [ ] Has a **stable review ID** in the JSON → **this decides the dedup key** (§7).
- [ ] Has a **verified-purchase** field (ML often lacks Amazon's "verified"
      flag — treat as nullable).
- [ ] **Actual review count** vs. the number displayed on the page.
- [ ] Per-run **cost** (≈ US$ 0.60 / 1,000 reviews) and runtime.

Output of this step: the real count (report it to the client), the locked field
mapping, and the dedup-key decision. Only then run the remaining 14 products.

If no actor delivers reliably within scope (e.g. it would require a custom
scraper), flag it to the client immediately and renegotiate or cancel — do not
discover this at delivery. Payment releases only on demo acceptance, so the
client carries no risk for non-delivery.

Candidate actors seen so far (verify, don't assume): ML review scrapers exist on
Apify that extract title/text/rating/date. Pick based on the validation, not the
marketing copy.

---

## 6. Key technical risks & constraints

**6.1 Volume is "whatever's public," not a fixed number.** The 500 cap is ours
to honor; the 200 "minimum" the client mentioned is **not guaranteeable** — some
products (esp. niche ones like the test D3) may return fewer. Per-product counts
will vary widely (e.g. 80 vs 480). This must be surfaced to the client *before*
the investor demo (§9).

**6.2 Dedup key depends on the actor's output.** If a stable review ID exists,
use it. If not, fall back to a deterministic hash. **Because we don't store the
author name (LGPD), the hash has fewer inputs** → collision risk on short
identical texts ("ótimo", "excelente") across products. Mitigate by hashing
`ml_item_id | review_date | rating | review_text`. Do not promise "never
duplicates" until the validation confirms which key is available.

**6.3 Apify cost runs on the client's account.** 15 products' worth of runs
consume her compute units / proxy traffic. Confirm her plan/limit before the
full batch so collection doesn't stall halfway (which can look like *our*
failure). The 500/product cap keeps this cheap.

**6.4 Supabase free tier = 500 MB.** 15 × ~500 text reviews ≈ 7,500 rows — far
under the limit. No real risk at this scope, but don't lift the cap without
rechecking.

**6.5 Source fragility.** Scraping is inherently brittle; the actor can break if
ML changes its pages. In scope: 7-day support. Ongoing maintenance is a separate
future offer, not included.

---

## 7. Database schema (Supabase / Postgres)

```sql
-- Products
create table products (
  id              uuid primary key default gen_random_uuid(),
  ml_item_id      text unique not null,        -- e.g. MLB25683624
  url             text not null,
  product_name    text,
  category        text not null,               -- creatina | whey-protein | vitamina-d | magnesio | omega-3
  reviews_count   int default 0,               -- collected
  efficacy_score  numeric,                      -- PHASE 2 (null now)
  ranking         int,                          -- PHASE 2
  created_at      timestamptz default now(),
  updated_at      timestamptz default now()
);

-- Reviews (one row per review; ready for Phase-2 AI to classify)
create table reviews (
  id                uuid primary key default gen_random_uuid(),
  product_id        uuid references products(id) on delete cascade,
  ml_item_id        text not null,             -- denormalized for easy panel filtering
  category          text not null,             -- denormalized for easy panel filtering
  dedup_key         text unique not null,      -- stable review_id OR hash(ml_item_id|date|rating|text)
  rating            int,                        -- 1..5
  title             text,
  review_text       text not null,
  review_date       date,
  verified_purchase boolean,                    -- nullable (confirm in validation)
  helpful_count     int,
  author_hash       text,                       -- anonymized; NEVER the name (LGPD)
  collected_at      timestamptz default now(),
  -- PHASE 2 (AI) reserved columns:
  efficacy_label    text,                       -- KEEP | GENERIC | EXCLUDE
  efficacy_score    numeric,
  efficacy_tags     text[]
);

create index on reviews (product_id);
create index on reviews (category);

-- Run state (resume + demo transparency)
create table collection_runs (
  id               uuid primary key default gen_random_uuid(),
  product_id       uuid references products(id),
  ml_item_id       text,
  apify_run_id     text,
  status           text,                        -- pending|running|succeeded|failed|partial
  reviews_fetched  int default 0,
  reviews_upserted int default 0,
  slice_info       jsonb,
  error            text,
  started_at       timestamptz default now(),
  finished_at      timestamptz
);
```

`unique (dedup_key)` is the basis for idempotency:
`insert ... on conflict (dedup_key) do update`.

---

## 8. Pipeline architecture & build order

```
config (.env)  →  for each product:
  upsert products
  → create collection_run(status=running)
  → trigger Apify actor run (input: product URL + maxReviews≤500 + sort)
  → poll run status until SUCCEEDED/FAILED (timeout + retry/backoff)
  → fetch dataset items (JSON)
  → normalize each item → review (map fields, compute dedup_key + author_hash, DROP author name)
  → batch upsert into reviews (on conflict do update)
  → update collection_run(status, counts) + products.reviews_count
```

**Build order:**
1. Validation (§5) — gate everything on this.
2. Schema migration (§7).
3. Single-product pipeline end-to-end (trigger → poll → fetch → normalize → upsert).
4. Loop over 15 with resume + idempotency + logging.
5. Package repo + README + SQL migration.
6. Live Supabase demo → release second 50%.

**Design decisions:**
- **Idempotency:** dedup on stable review ID; hash fallback per §6.2.
- **Resume:** read `collection_runs`; skip `succeeded` products; reprocessing is
  safe because of upsert.
- **Per-product cap:** set actor `maxReviews` (≤500); sort by most recent /
  most helpful for best signal.
- **Anonymization:** drop author name in `normalize`; optional non-PII
  `author_hash`.
- **Error handling:** retry transient network/Apify errors with backoff; on
  actor failure, mark `partial`, log, and **continue other products** — don't
  fail the whole batch.

---

## 9. Stack & external APIs

- **Python 3.11+**
- `httpx` / `requests` — Apify API
- `supabase-py` **or** `psycopg2` + PostgREST — upsert (server-side
  `service_role`, never client, never git)
- `pydantic` — normalize/validate actor JSON
- `python-dotenv` — config (`.env` + committed `.env.example`)
- `tenacity` — retries/backoff

**Apify REST (general shape):**
- Trigger: `POST https://api.apify.com/v2/acts/{actor}/runs?token=...` (input JSON),
  or `run-sync-get-dataset-items` for simple cases.
- Poll: `GET https://api.apify.com/v2/actor-runs/{runId}` → `data.status`.
- Dataset: `GET https://api.apify.com/v2/datasets/{defaultDatasetId}/items`.

---

## 10. Deliverables & acceptance criteria

1. Git repo: pipeline code, `requirements.txt`, `.env.example`.
2. SQL migration for the schema (§7).
3. Short Portuguese README: setup, how to run, schema data dictionary.
4. **Live demo:** all 15 products in the Supabase panel, filterable by product
   and category, with the **real per-product count shown transparently**.

Acceptance = client sees the above working live in her own Supabase panel.
That triggers release of the second 50%.

---

## 11. Client-communication norms (important — non-technical founder)

- The brief was assembled with AI help and contains internal contradictions
  (e.g. 4,000 vs 500 reviews) and pasted AI-chat fragments. Treat stated numbers
  as aspirations, not constraints, and confirm specifics.
- The client has expanded scope several times while holding price flat (1 → 5 →
  15 products; pushed for self-service). Each expansion was reframed as "minimum
  viable / non-negotiable," sometimes with soft emotional framing. This is normal
  negotiation, not bad faith — but **lock each agreement in writing** before
  acting, and expect another push.
- **"Done" = all publicly available reviews per product**, not a fixed number.
- **Phase 1 delivers collected reviews, not an efficacy ranking.** The ranking is
  the Phase-2 AI. If she expects the filtered Top-3 for an investor demo, that's
  Phase 2 — clarify before the demo, not during it.
- Steer ASIN/URL selection toward high-review-count products so a 15-product demo
  isn't thin.
- Funds in Workana escrow; secrets via invite/one-time-secret.

---

## 12. Open items checklist

- [ ] Real Apify token received (scoped, revocable).
- [ ] Supabase write access (member invite OR service_role via one-time-secret).
- [ ] Phase-1 milestone confirmed **funded** in Workana panel.
- [ ] Client's Apify plan/limit confirmed sufficient for 15-product batch.
- [ ] 15 product URLs received (3 per category, high-volume products).
- [ ] Validation run completed on test product; field mapping + dedup key locked.
- [ ] "Minimum 200" expectation corrected to "publicly available count."
- [ ] Investor-demo expectation aligned (collection ≠ efficacy ranking).
- [ ] Anthropic key declined / not held.
