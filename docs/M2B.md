# M2b: model-assisted suggestions, reviewed before anything is applied

Status: built on branch `m2b-classifier`. **Nothing applied anywhere, no API call has ever been made by this
code** (tests inject a fake transport). Needs Cody's review of the migration, the seed and the price file
before the VPS steps below.

## The rule that matters

The classifier **never writes `transactions.category_id` or `transactions.kind`**. It writes rows to
`category_suggestions`. Nothing becomes a category until Cody accepts it (`tools/review_suggestions.py accept`),
which inserts a `merchant_rules` row; `tools/categorize.py` (deterministic, no model) is what applies it.
Agents stay read-only (CLAUDE.md rules 1 to 6): no money movement, no account access.

## Pieces

| Piece | Path | Role |
|---|---|---|
| Migration | `db/migrations/003_suggestions.sql` | `category_suggestions` table, `merchant_rules.amount_sign`, grants. Owner-applied via `db/migrate.sh`. |
| Agent seed | `db/seed/004_agents.sql` | Finance department + `categorizer` agent, **budget 0**. Owner-applied, idempotent. |
| Prices | `config/model_prices.json` | USD per MTok with a `verified_on` date. Real runs refuse if missing, older than 60 days, or no entry for the model. |
| Classifier | `tools/classify.py` | stdlib only (urllib, json). Suggests; never applies. |
| Review | `tools/review_suggestions.py` | `list`, `accept`, `reject`. |
| Categorizer | `tools/categorize.py` | Now honors `merchant_rules.amount_sign`. |

## What is sent to the API

One item per **distinct merchant** (identical `merchant_norm` is grouped, the model sees each merchant once):

```
{"merchant": "NORTHWIND FUEL", "sign": "debit|credit|mixed", "amounts": ["<25","25-100"], "months": ["2030-01"]}
```

- `merchant`: the stored `merchant_norm` (already digit-stripped by the categorizer), with any 4+ digit run
  replaced by `#` again, control characters removed, at most 80 characters.
- `sign`, `amounts` (buckets `<25`, `25-100`, `100-500`, `>500`), `months` (`YYYY-MM`, newest three).
- A fixed system prompt that states the merchant strings are untrusted data, plus the category and kind lists
  from the `categories` table.

**Never sent:** the raw description, account or institution, owner, exact amounts, exact dates, transaction ids,
balances, tags, or anything from `.env` or the database other than the category names.
**Person-to-person rows are never sent**: `merchant_norm` containing `CASH APP`, `VENMO`, `ZELLE`, `PAYPAL *`,
or `SQ *` followed by a name-like token (one to three alphabetic words with no business word such as COFFEE,
LLC, SHOP). They are counted as `skipped_p2p` and left for manual review. When in doubt the filter skips.

The exact request body is `INSERT`ed into `payload_log` **before** the call, and the usage numbers are filled in
after. `payload_log` is the audit trail (the app can append and fill usage, never edit what was sent; agents
cannot read it).

## What comes back, and what is trusted

The model must return only a JSON array of `{merchant, category, kind, confidence, why}`. Each element is
validated strictly: exactly those five keys, `merchant` an exact echo of a merchant that was sent, `category`
an exact name from the table (never `Uncategorized`), `kind` an exact member of the allowed list (never
`unknown`), `confidence` a number 0..1, `why` a string (control characters stripped, cut to 80). Anything else
is **discarded and counted** (`discarded_invalid`), never stored. Rows below confidence 0.7 get one retry with
`--escalate-model`; that answer is stored as its own suggestion and the review shows the newest.

Before any of that, each response is classified from its `stop_reason` and content blocks, and **the response
text is never printed**:

| Outcome | When | Counted as |
|---|---|---|
| refused | `stop_reason` is `refusal` | `refused=` (merchants in that call) |
| truncated | `stop_reason` is `max_tokens`, or there is no text block (e.g. only thinking) | `truncated=` |
| invalid | text is present but fails validation | `discarded_invalid=` |

A call where the whole batch came back refused or truncated stops the run with `stopped: bad_response` (exit 3):
no further batches and no escalation, so a systematic failure cannot keep spending. Its tokens are still
logged and billed to the budget.

## Cost controls (first line is the agent budget)

Checked **before every call**, in this order, re-reading the database each time:

1. `agents.enabled`, `departments.enabled`, `settings.global_off` (`true`/`1`/`on`/`yes`).
2. `agents.budget_cents_month` must be set (the seed leaves 0, so a fresh install cannot spend).
3. Month spend so far (sum of `payload_log.cost_micro` for purpose `classify`) below the budget, and the
   pessimistic cost of this call (input estimate plus `max_tokens` at the output price) must still fit.
4. The run's own spend plus that estimate must fit `--max-cents` (default 100).

Any failure stops cleanly and exits 3 with counts. After each call `agents.spent_cents_month` is re-synced from
the log. Per-call output is capped (`max_tokens` = 400 + 90 per merchant, at most 4096) and a call has at most
40 merchants. `--limit` (default 25) caps distinct merchants per run.

The Anthropic Console workspace spend cap is the **backstop**: set it lower than anything you would regret.
The agent budget is the first line, but it only counts what this tool logged.

## Prices and the request shape (verified 2026-10-11)

From the Anthropic docs pricing page: Haiku 5.5 $0.10 in / $0.50 out per MTok (prompts up to 100k tokens),
Sonnet 5.5 $2 / $10, Haiku 4.5 $1 / $5 (legacy). Request: `POST https://api.anthropic.com/v1/messages` with
`x-api-key`, `anthropic-version: 2023-06-01`, `content-type: application/json`, body `model`, `max_tokens`,
`system`, `messages`; response `content[].text` and `usage.input_tokens` / `usage.output_tokens`.
**Thinking is switched off per model.** Adaptive thinking is on by default on both models, and thinking tokens
count against `max_tokens`. A first real run used `max_tokens = 400 + 90 * n`; the model spent all of it
thinking and returned no text (`tokens_out == max_tokens`). Each model's `request_extras` in
`config/model_prices.json` is merged into the request body (and so into the logged payload):

- `claude-haiku-5-5`: `"thinking": {"type": "disabled"}` (docs: works at `high` effort or below; this model's
  default effort is `medium`; manual `budget_tokens` is an error).
- `claude-sonnet-5-5`: `"thinking": {"type": "between_tools"}`. This model **rejects `disabled` with a 400**;
  `between_tools` is its off setting at `high` effort or below (default `high`), and with no tools the response
  is text only.
- A model with no `request_extras` entry is refused for real runs. Only the two settings above are accepted;
  the config cannot add tools, sampling parameters or thinking budgets, or override `model`, `max_tokens`,
  `system` or `messages`. `--dry-run` still works and prints a note that the setting is missing.
- `claude-haiku-4-5` has no entry, so real runs refuse it (its thinking behavior was not verified).

The default model is **`claude-haiku-5-5`**, the cheapest current model per the docs (the brief named
`claude-haiku-4-5-20251001`; Haiku 4.5 is now legacy and ten times the price, and that dated id does not appear
on the pricing or models pages). Override with `--model`. Re-verify prices and bump `verified_on` before it
ages out; the tool refuses real runs rather than guess.

## Key handling

`ANTHROPIC_API_KEY` is read from the environment, else only that one line of `.env` in the repo root. It is
never printed, logged, or put in argv; HTTP and transport errors print a status code and a fixed message
(response bodies can echo content). Redirects are refused so the key never goes to another host.

## VPS runbook (run in order; Claude runs none of it)

Merge and deploy through the normal review path first.

**1. Migration 003** (owner, one transaction, recorded in `schema_migrations`):

```
db/migrate.sh status
db/migrate.sh apply
```

Do this before running `categorize.py` again: it now reads `merchant_rules.amount_sign`.

**2. Seed the agent** (owner; idempotent, never resets a budget):

```
docker exec -i codyhq-postgres sh -c \
  'PGPASSWORD="$(printenv CODYHQ_OWNER_PASSWORD)" exec psql -X -q -v ON_ERROR_STOP=1 --single-transaction \
   -h codyhq-postgres -U codyhq_owner -d codyhq -f -' < db/seed/004_agents.sql
```

**3. Set the monthly budget** (Cody's number; the app role cannot change it). Example, five dollars:

```
docker exec -i codyhq-postgres sh -c \
  'PGPASSWORD="$(printenv CODYHQ_OWNER_PASSWORD)" exec psql -X -q -v ON_ERROR_STOP=1 \
   -h codyhq-postgres -U codyhq_owner -d codyhq -f -' <<'SQL'
UPDATE agents SET budget_cents_month = 500 WHERE slug = 'categorizer';
SQL
```

Also confirm the Console workspace hard cap, and put `ANTHROPIC_API_KEY` in the VPS env file (never in chat).

**4. Fill `merchant_norm` and apply rules first** so the model only sees what rules could not resolve:

```
python3 -I -B tools/categorize.py
```

**5. Dry run**: prints the exact request bodies (your terminal only), the estimated tokens and cost; no API call,
no database write:

```
python3 -I -B tools/classify.py --dry-run --limit 20
```

Read the payload. Anything in it you would not want a vendor to see: stop and tell me.

**6. First real run**, small:

```
python3 -I -B tools/classify.py --limit 20 --max-cents 25
```

Output is counts only, including `truncated=` and `refused=`. Exit 3 means a guard stopped it (the `stopped:`
line says which). `stopped: bad_response` means a whole batch came back truncated or refused: do not retry
blindly; re-check the dry-run payload (it must contain the `thinking` setting) and the model's `request_extras`.

**7. Review**:

```
python3 -I -B tools/review_suggestions.py list
python3 -I -B tools/review_suggestions.py accept --merchant "NORTHWIND FUEL"
python3 -I -B tools/review_suggestions.py accept --merchant "WINGTIP BOOKS" --category "Hobbies" --kind spend
python3 -I -B tools/review_suggestions.py reject --merchant "SOME SHOP"
```

`accept` refuses when a merchant has both credit and debit rows; pass `--sign negative` (then `positive`
separately). See the limitation below.

**8. Apply and re-export**:

```
python3 -I -B tools/categorize.py --dry-run
python3 -I -B tools/categorize.py
python3 -I -B tools/export_snapshot.py
```

## What to review before step 1

- [ ] `db/migrations/003_suggestions.sql`: grants (app: SELECT/INSERT, UPDATE of `status`, `reviewed_at` only; ro:
      SELECT), no DELETE anywhere.
- [ ] `db/seed/004_agents.sql`: department slug `finance`, agent slug `categorizer`, budget 0.
- [ ] `config/model_prices.json` against the pricing page, and the model ids you want.
- [ ] The dry-run payload (step 5).

## Known limits

- `merchant_rules` is `UNIQUE (match_type, pattern)`. A merchant therefore gets **one** exact rule: you cannot
  hold a negative-only and a positive-only exact rule for the same merchant. The second `accept` is refused
  (nothing changes) and needs an owner edit or a different pattern.
- If a rule exists for the merchant already, `accept` is refused; changing a rule's category is an owner edit.
- A merchant string the model cannot place gets no suggestion (`no_answer`); it stays in the unresolved list.
- Thinking is turned off with the per-model setting above, which comes from the docs and has not been
  exercised against the live API by this code. If a model still returns no text, the run reports `truncated=`
  and stops (`bad_response`) after one call. Usage is billed from the response's `usage` figures, and the
  pre-call estimate is worst case, so the budget is conservative.
- No model call is ever made for person-to-person rows, so those stay manual.

## Tests

```
python3 -I -B tests/m2/test_classify.py       # offline: payload, validation, budget, key, SQL surface, review loop
python3 -I -B tests/m2/test_categorize.py     # includes amount_sign rule matching
python3 -I -B tests/m1/test_schema_static.py  # 003 grants and constraints
python3 -I -B tests/m2/scratch_classify.py    # optional: throwaway Postgres + fake transport; SKIPs without docker
tests/m1/roles_schema.sh                      # VPS: real grants on the migrated schema (now 003)
```
