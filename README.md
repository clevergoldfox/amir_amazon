# Pipeline de Coleta de Resenhas — Fase 1
### Mercado Livre Brasil → Supabase

Coleta as resenhas públicas de produtos do Mercado Livre e as grava, de forma
estruturada e **idempotente**, no Supabase (Postgres) — prontas para a IA da
Fase 2 classificar. **A Fase 1 não gera ranking nem score de eficácia** (isso é
Fase 2); ela entrega apenas a coleta organizada por produto e categoria.

> Referência completa de decisões e restrições:
> [HANDOFF](refer/HANDOFF_Fase1_Pipeline_Resenhas_ML.md). Leia as §0–§3.

---

## ⚠️ Status atual — bloqueadores (HANDOFF §0)

A pipeline está **construída e testada offline**, mas a execução contra serviços
reais depende de 3 itens que **ainda não foram entregues**:

| # | Pendência | O que falta | Detalhe |
|---|---|---|---|
| 1 | **Credenciais reais** | Token Apify + chave Supabase | A cliente enviou placeholders (`apify_api_[seu token aqui]`, `eyJhbGci...[sua chave aqui]`). |
| 2 | **Acesso de escrita ao Supabase** | `service_role` (ou convite de membro) | A chave enviada é a **anon**, que não escreve sob RLS. |
| 3 | **Escrow financiado** | Confirmação no painel Workana | O comprovante de boleto enviado **não** é prova de escrow. |

O comando `python run.py check` valida itens 1 e 2 localmente e **bloqueia** com
mensagem clara se um placeholder/anon for detectado. A **validação de um produto**
(§5) pode rodar como cortesia assim que houver um token Apify real; o **batch de
15** só após o escrow confirmado.

---

## Resultado da validação §5 (2026-06-03)

Validados 2 actors de resenhas do ML no produto de teste `MLB25683624`:

| Actor | Resenhas | ID estável | Veredito |
|---|---|---|---|
| **`saswave/mercadolibre-reviews-scraper`** | **200** (limpas) | `id` (único) | ✅ **escolhido** |
| `easyapi/mercadolibre-reviews-scraper` | 0 | — | ❌ descartado |

Decisões travadas (já no código e no `.env`):
- **Actor:** `saswave~mercadolibre-reviews-scraper` — input `{domain, skus[], max_reviews_per_product, order}`.
- **dedup_key:** campo `id` estável e único → `ACTOR_REVIEW_ID_FIELD=id` (idempotência forte, sem risco de colisão de hash).
- **Mapeamento:** texto=`content`, nota=`rating`. **Sem** nome de autor (ótimo p/ LGPD) e **sem** "compra verificada" (esperado no ML, fica null).
- **Datas:** o actor entrega data **relativa** em PT ("Hoje", "Há 2 meses") em `date_str`; convertida em `review_date` por `parse_relative_pt_date` (aproximada p/ semanas/meses/anos; não afeta a dedup).
- **Custo observado:** ~US$ 0,18 por ~200 resenhas. ⚠️ A conta Apify da cliente está no plano **FREE** — o batch de 15 produtos pode encostar/exceder o crédito gratuito (§6.3); confirmar antes do lote completo.

## Arquitetura

```
config (.env)  →  para cada produto:
  upsert products
  → cria collection_run(status=running)
  → dispara actor Apify (input: URL + maxReviews≤500 + sort)
  → polling até SUCCEEDED/FAILED (timeout + retry/backoff)
  → busca itens do dataset (JSON)
  → normaliza (mapeia campos, calcula dedup_key + author_hash, DESCARTA o nome)
  → upsert em lote em reviews (on conflict do update)
  → atualiza collection_run(status, counts) + products.reviews_count
```

| Arquivo | Responsabilidade |
|---|---|
| [src/config.py](src/config.py) | Carrega/valida `.env`; guardas anti-placeholder e anti-anon. |
| [src/models.py](src/models.py) | Modelos pydantic (`NormalizedReview`, `ProductInput`). |
| [src/normalize.py](src/normalize.py) | Mapeia JSON do actor → resenha; `dedup_key`, `author_hash`, **drop do nome (LGPD)**. |
| [src/apify_client.py](src/apify_client.py) | REST Apify: dispara → polling → busca dataset (retry/backoff). |
| [src/db.py](src/db.py) | Supabase: upserts idempotentes + estado de execução. |
| [src/pipeline.py](src/pipeline.py) | Orquestra coleta por produto, com resume e isolamento de erro. |
| [src/validate.py](src/validate.py) | Validação obrigatória do actor (§5). |
| [run.py](run.py) | CLI: `check` · `validate` · `run-one` · `run-all`. |
| [sql/001_init.sql](sql/001_init.sql) | Migração do esquema (§7). |

---

## Setup

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows
# source .venv/bin/activate     # Linux/macOS
pip install -r requirements.txt

cp .env.example .env            # depois preencha com valores REAIS
```

**Aplique a migração** (cria `products`, `reviews`, `collection_runs`):

```bash
# Opção 1 (recomendada): runner automático — precisa de SUPABASE_DB_URL no .env
python apply_migration.py

# Opção 2 (manual): Supabase → SQL Editor → cole sql/001_init.sql → Run
```
A migração é idempotente — pode ser re-executada sem risco.

### Variáveis de ambiente (`.env`)

| Variável | Obrigatória | Descrição |
|---|---|---|
| `APIFY_TOKEN` | sim | Token Apify (de preferência dedicado e revogável). |
| `APIFY_ACTOR_ID` | para coletar | Actor de resenhas do ML, definido **após a validação (§5)**. |
| `SUPABASE_URL` | sim | URL do projeto (já fornecida). |
| `SUPABASE_SERVICE_ROLE_KEY` | sim | Chave `service_role` (servidor; **nunca** no git; rotacionar após a demo). |
| `MAX_REVIEWS_PER_PRODUCT` | não | Cap por produto (≤ 500). Padrão 500. |
| `REVIEW_SORT` | não | Ordenação pedida ao actor (`recent`/`helpful`). |
| `ACTOR_REVIEW_ID_FIELD` | não | Campo de ID estável da resenha (definido na §5). Vazio → hash de fallback. |
| `ACTOR_RUN_TIMEOUT_SECONDS` | não | Timeout do run do actor. Padrão 900. |

---

## Como rodar

```bash
# 0) Conferir credenciais sem chamar a rede (detecta placeholder/anon)
python run.py check

# 1) VALIDAÇÃO (§5) — já executada; re-rode se trocar de actor. Não escreve no Supabase.
python run.py validate --actor saswave~mercadolibre-reviews-scraper \
  --url https://www.mercadolivre.com.br/p/MLB25683624
#   → reporta: contagem real, mapa de campos, candidato a dedup_key, custo/tempo.

# 2) Um produto de ponta a ponta
python run.py run-one --item-id MLB25683624 \
  --url https://www.mercadolivre.com.br/p/MLB25683624 --category vitamina-d

# 3) Os 15 produtos (5 categorias × 3), com resume automático
cp products.example.json products.json   # preencha as 15 URLs reais
python run.py run-all --products products.json
```

**Resume:** `run-all` pula produtos que já têm um `collection_run` com
`status=succeeded`. Reprocessar é seguro — o upsert por `dedup_key` nunca duplica.

**Testes offline (sem rede):**
```bash
.venv/Scripts/python.exe -m tests.test_offline
```

---

## Dicionário de dados (esquema §7)

### `products`
| Coluna | Tipo | Notas |
|---|---|---|
| `id` | uuid | PK. |
| `ml_item_id` | text | **unique**; ex. `MLB25683624`. |
| `url` | text | URL do produto no ML. |
| `product_name` | text | Nome (opcional). |
| `category` | text | `creatina`/`whey-protein`/`vitamina-d`/`magnesio`/`omega-3`. |
| `reviews_count` | int | Resenhas coletadas (preenchido pela pipeline). |
| `efficacy_score` | numeric | **Fase 2** (null agora). |
| `ranking` | int | **Fase 2**. |
| `created_at` / `updated_at` | timestamptz | |

### `reviews`
| Coluna | Tipo | Notas |
|---|---|---|
| `id` | uuid | PK. |
| `product_id` | uuid | FK → `products`. |
| `ml_item_id` / `category` | text | Desnormalizados p/ filtro no painel. |
| `dedup_key` | text | **unique** — base da idempotência (§6.2). |
| `rating` | int | 1..5 (fora disso vira null). |
| `title` / `review_text` | text | `review_text` é obrigatório. |
| `review_date` | date | Parseada de vários formatos. |
| `verified_purchase` | boolean | **nullable** — o ML costuma não expor. |
| `helpful_count` | int | Quando disponível. |
| `author_hash` | text | **Anonimizado; nunca o nome (LGPD §3).** |
| `collected_at` | timestamptz | |
| `efficacy_label` / `efficacy_score` / `efficacy_tags` | — | **Fase 2 (IA)** — reservadas, null agora. |

### `collection_runs`
Estado por execução (`pending`/`running`/`succeeded`/`failed`/`partial`),
contadores, `apify_run_id`, `error` e timestamps — base do resume e da
transparência na demo.

---

## Decisões importantes

- **Idempotência (§6.2):** `dedup_key` usa o ID estável de resenha quando o
  actor o expõe; senão, `hash(ml_item_id | review_date | rating | review_text)`.
  Incluímos `ml_item_id` no hash para reduzir colisão entre textos curtos
  idênticos ("ótimo", "excelente") de produtos diferentes — risco agravado por
  não armazenarmos o nome do autor (LGPD).
- **LGPD (§3):** o nome do autor é usado apenas para derivar um `author_hash`
  não reversível e então **descartado** na normalização — nunca chega ao banco.
- **Volume é "o que for público" (§6.1):** o cap de 500 é nosso para honrar; o
  "mínimo 200" mencionado pela cliente **não é garantível** — produtos de nicho
  podem retornar menos. A contagem real por produto é exibida com transparência.
- **Isolamento de erro (§8):** a falha de um produto marca `failed`/`partial`,
  loga e **segue** para os demais — não derruba o batch inteiro.

---

## Entregáveis (§10)

1. Código da pipeline + `requirements.txt` + `.env.example`. ✅
2. Migração SQL do esquema (§7). ✅
3. README em português com setup e dicionário de dados. ✅
4. **Demo ao vivo:** os 15 produtos no painel Supabase, filtráveis por produto e
   categoria, com a contagem real por produto exibida. ⏳ *(depende dos
   bloqueadores §0)*

Aceite = a cliente vê o item 4 funcionando no próprio painel → libera os 50%
restantes.
