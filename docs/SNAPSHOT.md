# Ledger snapshot for the site

The Finance barn's Ledger panel reads `web/data/ledger.json`. The site never talks to the database: a
read-only exporter writes that file, and the web container serves it as a static file.

## Run the exporter after every import

```
python3 -I -B tools/export_snapshot.py
```

Run it on the VPS from the repo root after every import (and after `reconcile` is ok). It prints counts only:
`snapshot written: accounts=N recent=50 needs_review=N`. Until it has run once, the panel says
"no snapshot yet".

## What it does and does not do

- Read-only `SELECT`s as `codyhq_ro` inside `BEGIN READ ONLY`, through `docker exec ... psql` in the
  `codyhq-postgres` container. The password is read inside that container; no database credential is in the
  web container, in argv, or in a file.
- Writes `web/data/ledger.json` atomically (temp file in the same directory, then rename). A failed run
  leaves the previous snapshot in place.
- `web/data/` is gitignored. Never commit the snapshot.
- `./web` is mounted read-only into `codyhq-web`, which covers `web/data/`. Same published address
  (Tailscale IP, port 5680); no new port, no new container.

## Contents

`generated_at`, `needs_review` count, and per account: name, owner label, row count, min/max posted date,
last import time and 12 months of income (sum of positives), spend (sum of negatives) and net. Plus the 50
most recent transactions across accounts (date, account name, merchant or description, amount in cents,
owner, source category). Needs-review rows are excluded from totals and the recent list.

Descriptions have 4+ digit runs replaced by `#`. There are no account numbers in the ledger. Person names
that appear inside a free-text description cannot be detected by the exporter; the file is served on the
tailnet only, like the rest of the site.

## Rendering

`web/ledger.js` builds the panel with `textContent` only (no `innerHTML`); `tests/m1/test_snapshot.py`
checks that a `<script>` description is drawn as text.

## Schema 2 and the dashboard (branch ledger-v2)

`config/ledger_view.json` (committed, non-secret) decides what counts as spending: categories in
`exclude_from_spend` (payments, transfers, retirement) are never in or out; their volume is exported
separately as `transfers_cents` per month so nothing is hidden. `groups` maps bank category labels to display
groups; unknown labels fall into Uncategorized. Grouping is applied in Python by the exporter, not in SQL.

New fields (schema 2, additive): `months`, `last_full_month`, `groups`, `monthly_all`, `spend_by_group`
(month -> group -> cents), `uncategorized_share`, `owners` (cody/partner/joint monthly in/out) and
`top_merchants_90d` (scrubbed description, count, total). A schema-1 file shows "no snapshot yet" until the
exporter is re-run.

The Ledger opens as a full-viewport overlay (header strip, last-full-month KPIs, spend donut with month
selector, 12-month in/out bars with owner toggle, top merchants, account cards, recent transactions with an
account filter). It uses the existing theme tokens, follows Night mode, skips the donut fade under
reduced-motion, and every dollar amount carries `.amt` so Hide $ blurs it.

### Real-browser check

`tests/m1/browser_ledger.js` drives the overlay in Chromium with Playwright against a static server that
serves `web/` and a synthetic `data/ledger.json` from memory (nothing is written to disk). It needs
`playwright-core` and a Chromium-family browser, located from the environment:

```
PLAYWRIGHT_CORE=/path/to/node_modules/playwright-core CHROME_PATH=/path/to/chrome node tests/m1/browser_ledger.js
```

It is also run by `tests/m1/test_snapshot.py` and is skipped, with the reason, when either is missing.

## Categories (M2a)

After `tools/categorize.py` has run, the exporter groups by `categories.name` (via `category_id`) and uses
`kind` to keep transfers, card payments and retirement contributions out of in/out. Rows nobody has
categorized behave as before. See `docs/M2A.md`.

## Schema 3 and the room cards (branch ui-rooms)

Schema 3 is additive over schema 2: one new field, `debt_monthly`, one entry per month in `months`:
`debt_payment_cents` (outflows of rows with kind `debt_payment`, excluding the Loan Payment category),
`loan_payment_cents` (outflows of the Loan Payment category, whatever its kind) and `total_cents`. The inflow
side of a card payment is never counted, so a payment is counted once. There is no new SELECT: the totals come
from the same per-(account, owner, month, category, kind) aggregate. The renderer accepts schema 2 and 3; a
schema 3 file without `debt_monthly`, or any other schema, is shown as unreadable.

Three room cards are drawn between the KPIs and the donut, in the overlay and in the inline section:

- **Cash flow, 12 months**: in, out and net totals, a trend of all three, and how many months were below zero.
  Uses `monthly_all`.
- **Budget pace**: this (partial) month's spend per group against the average of the 3 full months before it,
  from `spend_by_group`. A group is flagged when it is more than 20% over that average; the flag is text
  ("over +NN%"), not colour only. A group with no history is "new" and never flagged. Exactly 20% over is not
  flagged. Early in the month a flag is real and a quiet group may still catch up, and the card says so.
- **Debt payments, 12 months**: debt and loan payment totals per month (stacked bars), last full month against the
  one before, 12-month total and monthly average. On a schema 2 file it asks for a re-export instead.

States: both mounts say "loading the snapshot" until the fetch finishes; a 404 says no snapshot yet; bad JSON, an
unknown schema or a failed draw says the snapshot is unreadable or from a different version; any other HTTP error
or network failure says it could not be loaded. All use the same calm card and the NO SNAPSHOT chip; nothing
throws.

## Bills from email (additive, schema stays 3)

`bills`: up to 60 rows from the `bills` table (`docs/BILLS.md`), emailed in the last 90 days or still open, newest due date first.
Each: `biller` (display name), `kind` (`bill` or `payment`), `status` (`paid`, `minimum_paid`, `nothing_due`, `due`, `overdue`, `check`,
`payment`), `amount_cents` (null when the email had none), `minimum_cents`, `due_date`, `date` (from the email), `paid_cents`
and `paid_date` (the linked payment). A page that predates the key ignores it; a snapshot without it, or with an empty list,
draws no Bills section. The exporter reads it as `codyhq_ro`, like everything else here.

