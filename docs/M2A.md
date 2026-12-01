# M2a: deterministic categorizer

Status: built on branch `m2a-categorizer`, **nothing applied anywhere**. No API call, no key, no model. The
seed is reviewed by Cody before it touches a database.

## What it is

| Piece | Path | Role |
|---|---|---|
| Taxonomy seed | `db/seed/003_categories.sql` | 35 rows into `categories`. Owner-applied, idempotent (`ON CONFLICT (name) DO NOTHING`). **Not** in `db/migrations`, so `db/migrate.sh` never applies it. |
| Bank label map | `config/category_map.json` | bank `source_category` label -> `{category, kind}`. Committed, non-secret. |
| Categorizer | `tools/categorize.py` | fills `merchant_norm`, `category_id`, `kind` (and rule `owner_override` / `tags`) as `codyhq_app`. |
| Exporter | `tools/export_snapshot.py` | groups by `categories.name`, falls back to `source_category`. Schema 2 fields unchanged. |
| View config | `config/ledger_view.json` | display groups; now knows Gas, Taxes, Accounting Fees, Fees, Hair, Membership and the rest. |

### What the categorizer does, per transaction with `category_id IS NULL`

Rows that already have a category (manual or from an earlier run) are never read, never overwritten, and never
change a rule's `hit_count`. A re-run therefore changes nothing.

1. `merchant_norm`: uppercase; leading `PURCHASE`, `DEBIT CARD PURCHASE`, `POS`, `ACH DEBIT`, `CHECKCARD`
   stripped; digit runs and `#` removed; whitespace collapsed; first 80 characters. `7-ELEVEN` becomes `ELEVEN`
   (digits are removed, then edge punctuation).
2. `merchant_rules`: `exact` first, then `contains`, then `regex`. Inside a type the longest pattern wins, then
   the lower id. Matching is against `merchant_norm` (uppercase, no digits), so write patterns without digits and
   in uppercase (`contains` and `exact` are uppercased for you; regex is case-insensitive). Regex is Python `re`.
   A hit sets category, kind, `owner_override` and adds the rule's tags, and bumps `hit_count`.
   Rules with no `category_id` are ignored (they could never resolve a row). An invalid regex is skipped and
   counted.
3. Otherwise the bank label map. `Gas` and `Gasoline` both map to Gas. `Payment` maps to Card Payment
   Received / transfer **only when the amount is positive**; a negative `Payment` stays unresolved.
4. `kind` comes from the rule or the map, else it stays as it was (`unknown`).

Unresolved rows keep `category_id` NULL. They are counted by reason (`no_label`, `generic_label` for
Other/Purchase, `unknown_label`, `sign_mismatch`, `category_missing`) and only their `merchant_norm` is filled.

### What the exporter changes

- Category for grouping = `categories.name` via `category_id`, else the bank label, else `(none)`.
- A row is **not spending** (it goes to `transfers_cents`, not in/out) when `kind` is `transfer`,
  `investment_transfer` or `debt_payment`, **or** when `kind = 'unknown'` and its bank label is in
  `exclude_from_spend`. Until you run the categorizer every row is `unknown`, so the output is exactly what it
  was before.
- Taxes and Accounting Fees are categorized and **not** tagged `business-review`. They show up as their own
  categories (Taxes & Fees group) so you can decide.

## Guarantees (and how they are checked)

- `codyhq_app` is only asked to `UPDATE` `merchant_norm`, `category_id`, `kind`, `owner`, `tags` on
  `transactions` and `hit_count` on `merchant_rules`. `tests/m2/test_categorize.py` parses the generated SQL;
  `tests/m2/scratch_categorize.py` proves against real Postgres that `amount_cents`, `raw_description`,
  `dedupe_key`, `source_category`, `posted_date` and `import_id` are not updatable.
- The write is one transaction. The `UPDATE` carries `t.category_id IS NULL`, so a row someone categorized
  between the read and the write is skipped.
- Output is counts, category names, scrubbed unknown bank labels and up to 15 unresolved `merchant_norm` values.
  Never an amount, date, account, or raw description. `psql` stderr is never printed.
- The password is read inside the `codyhq-postgres` container; it never reaches this process or argv.

## VPS commands, in order

All from the repo root on the VPS after the branch is merged and deployed through the normal review path
(`codyhq-apply`). Nothing below is run by Claude.

**0. Review the seed.** Read `db/seed/003_categories.sql` and `config/category_map.json`. Anything you would
name differently: change the file and re-review before applying (a seed row, once applied, is renamed by an
owner `UPDATE`, not by editing the file).

**1. Apply the seed as the owner role** (one transaction; safe to repeat):

```
docker exec -i codyhq-postgres sh -c \
  'PGPASSWORD="$(printenv CODYHQ_OWNER_PASSWORD)" exec psql -X -q -v ON_ERROR_STOP=1 --single-transaction \
   -h codyhq-postgres -U codyhq_owner -d codyhq -f -' < db/seed/003_categories.sql
```

Check the count (expect 35 on a database that had no categories):

```
docker exec -i codyhq-postgres sh -c \
  'PGPASSWORD="$(printenv CODYHQ_OWNER_PASSWORD)" exec psql -X -q -tA -h codyhq-postgres -U codyhq_owner -d codyhq \
   -c "SELECT count(*) FROM categories;"'
```

**2. Dry run** (runs every statement, then ROLLBACK; prints counts only):

```
python3 -I -B tools/categorize.py --dry-run
```

**3. Real run:**

```
python3 -I -B tools/categorize.py
```

Run it again straight away: `rows_changed=0` is the idempotence check.

**4. Re-export the snapshot** and reload the page (the page fetches `ledger.json` once per load):

```
python3 -I -B tools/export_snapshot.py
```

Exit codes for `categorize.py`: 0 ok, 1 database failure (fixed message, no detail), 2 refused (bad map, or the
categories table is empty: apply the seed first).

## Adding categories later (m2a-categories: Water, Loan Payment, Loan Proceeds)

The seed grew from 32 to 35 rows: `Water` (fixed, spend), `Loan Payment` (debt, spend) and `Loan Proceeds`
(transfer, not spend). On a database that already ran the 32-row seed, **re-run step 1 as owner**; it is
idempotent (`ON CONFLICT (name) DO NOTHING`), so only the three new rows are inserted and nothing existing
is touched. Expect the count check to say 35.

- `Water` is in the Home & Bills group. `Loan Payment` is the only member of the new **Debt Service** group
  (own slice colour, light and Night).
- `Loan Proceeds` is in no spend group. Once a row has `kind = 'transfer'` the exporter counts it in
  `transfers_cents`, not in/out. Nothing assigns these categories automatically yet: no bank label or rule
  maps to them, so add `merchant_rules` (or set them by hand) and re-run the categorizer.

## Adding categories later, again (m2c-categories: General Merchandise, Rewards, Side Income)

`db/seed/005_categories_extra.sql` adds three rows on top of seed 003 (35 -> 38). Same rules: owner-applied,
idempotent, not in `db/migrations`.

| Category | grp | is_spend | Use |
|---|---|---|---|
| General Merchandise | variable | true | Shopping-type spend that is not Electronics/Clothing/Hair/Pharmacy |
| Rewards | income | false | Card points / cash-back credits; pair with `kind = 'refund'` |
| Side Income | income | false | Cash App payouts and other small side payments |

- `General Merchandise` is in the existing **Shopping** group (same slice colour; no new palette entry).
- `Rewards` and `Side Income` are in no spend group, like `Paycheck`: the exporter counts positive amounts of any
  non-transfer category as income, so they show up in income without a group.
- Nothing assigns them automatically (no bank label maps to them); use `merchant_rules`, the classifier review,
  or set them by hand, then re-run the categorizer.

Apply as owner (VPS, from the repo root; the same pattern as step 1, one transaction, safe to repeat):

```
docker exec -i codyhq-postgres sh -c \
  'PGPASSWORD="$(printenv CODYHQ_OWNER_PASSWORD)" exec psql -X -q -v ON_ERROR_STOP=1 --single-transaction \
   -h codyhq-postgres -U codyhq_owner -d codyhq -f -' < db/seed/005_categories_extra.sql
```

Expect the category count (step 1's check) to say 38.

## Adding categories later, a third time (m2c-categories-2: Medical, Pets, Donations)

`db/seed/006_categories_more.sql` adds three rows on top of seeds 003 and 005 (38 -> 41). Same rules:
owner-applied, idempotent, not in `db/migrations`.

| Category | grp | is_spend | Group in the ledger view |
|---|---|---|---|
| Medical | variable | true | Home & Bills |
| Pets | variable | true | Home & Bills |
| Donations | variable | true | Fun & Hobbies |

No new group and no new palette colour (the donut stays at 9 slices). Nothing assigns these automatically;
use `merchant_rules` or the classifier review, then re-run the categorizer. Medical expenses are only
categorized here, not tagged for any tax purpose.

Apply as owner (VPS, from the repo root; one transaction, safe to repeat):

```
docker exec -i codyhq-postgres sh -c \
  'PGPASSWORD="$(printenv CODYHQ_OWNER_PASSWORD)" exec psql -X -q -v ON_ERROR_STOP=1 --single-transaction \
   -h codyhq-postgres -U codyhq_owner -d codyhq -f -' < db/seed/006_categories_more.sql
```

Expect the category count (step 1's check) to say 41 once seeds 003, 005 and 006 are all applied.

## What to review

Dry-run output first, then after the real run and re-export:

- [ ] `rows_seen` equals the number of rows with no category (compare to what the exporter shows as
      Uncategorized before you started).
- [ ] `outcome: rule=… bank_label=… unresolved=…` adds up to `rows_seen`.
- [ ] `category_missing_in_db` is absent. If present, the seed was not applied or a name differs.
- [ ] `unknown_labels` lists bank labels the map has never seen. Add each to `config/category_map.json`
      (or decide it should stay unresolved).
- [ ] `by_category`: skim for a category that is much bigger than you expect (a too-greedy label).
- [ ] **Taxes and Accounting Fees**: count and list them in the new Taxes & Fees group; decide separately
      whether any should carry `business-review` (nothing is tagged automatically).
- [ ] **Payment**: positive ones became Card Payment Received / transfer; a `sign_mismatch` count above zero is
      a negative `Payment` row worth looking at.
- [ ] **Credit Card Payment / Transfer / Retirement** are out of in and out; `transfers_cents` carries their
      volume, so nothing is hidden. Net should not have jumped for no reason.
- [ ] The **top 15 unresolved merchants**: each is a candidate `merchant_rules` row (pattern, category, kind).
      Add them as `source = 'manual'` rules, then re-run; only the still-uncategorized rows are touched.
- [ ] Interest: positive interest is income (kind `interest`), negative is a charge in the Taxes & Fees group.
- [ ] After re-export: `Uncategorized` share in the Ledger KPI dropped, and last full month in/out/net still
      reconcile with the statement (`importer reconcile`).

## Tests

```
python3 -I -B tests/m2/test_categorize.py          # offline, MemoryStore + fake psql runner
python3 -I -B tests/m2/scratch_categorize.py       # optional: throwaway Postgres; SKIPs without docker
python3 -I -B tests/m1/test_snapshot.py            # exporter incl. kind-based exclusion
```

## Not in M2a

No model call, no `payload_log` rows, no Haiku pass, no review UI, no transfer pairing (`transfer_pair_id`).
Those are the rest of M2.
