-- 001: core ledger tables. Run by codyhq_owner via db/migrate.sh (one transaction; do not add BEGIN/COMMIT).
-- Amounts are integer cents, signed from the account holder's net-worth view:
-- negative = money out / liability up, positive = money in / liability down.
-- No account or card numbers are stored anywhere in this schema.
-- Grants live at the bottom of this file, one decision per table. There is no DELETE or TRUNCATE
-- grant to codyhq_app or codyhq_ro anywhere; correcting a row is an UPDATE of named columns.

CREATE TABLE accounts (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name        text NOT NULL,
  institution text NOT NULL,
  kind        text NOT NULL CHECK (kind IN ('checking','savings','credit_card','loan','investing')),
  owner       text NOT NULL CHECK (owner IN ('cody','partner','joint')),
  adapter     text NOT NULL,
  active      boolean NOT NULL DEFAULT true,
  UNIQUE (institution, name)
);

CREATE TABLE imports (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  account_id       bigint NOT NULL REFERENCES accounts(id),
  adapter          text NOT NULL,
  file_sha256      text NOT NULL CHECK (file_sha256 ~ '^[0-9a-f]{64}$'),
  filename         text NOT NULL,
  imported_at      timestamptz NOT NULL DEFAULT now(),
  rows_read        integer NOT NULL DEFAULT 0 CHECK (rows_read >= 0),
  rows_inserted    integer NOT NULL DEFAULT 0 CHECK (rows_inserted >= 0),
  rows_skipped     integer NOT NULL DEFAULT 0 CHECK (rows_skipped >= 0),
  rows_quarantined integer NOT NULL DEFAULT 0 CHECK (rows_quarantined >= 0),
  status           text NOT NULL DEFAULT 'running' CHECK (status IN ('running','complete','failed')),
  notes            text
);
-- Re-importing the same file is allowed (it records a no-op import), so this is an index, not UNIQUE.
CREATE INDEX imports_account_file_idx ON imports (account_id, file_sha256);

CREATE TABLE categories (
  id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name      text NOT NULL UNIQUE,
  parent_id bigint REFERENCES categories(id),
  grp       text NOT NULL CHECK (grp IN ('fixed','variable','income','debt','savings','business_review','transfer')),
  is_spend  boolean NOT NULL
);

CREATE TABLE transactions (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  account_id       bigint NOT NULL REFERENCES accounts(id),
  import_id        bigint NOT NULL REFERENCES imports(id),
  -- NULL only for quarantined rows whose date could not be parsed.
  posted_date      date,
  status           text NOT NULL CHECK (status IN ('posted','pending')),
  amount_cents     bigint NOT NULL,
  raw_description  text NOT NULL,
  merchant_norm    text,
  category_id      bigint REFERENCES categories(id),
  kind             text NOT NULL DEFAULT 'unknown'
                   CHECK (kind IN ('spend','income','transfer','debt_payment','investment_transfer','refund','fee','interest','unknown')),
  owner            text NOT NULL CHECK (owner IN ('cody','partner','joint')),
  transfer_pair_id bigint REFERENCES transactions(id),
  source_category  text,
  tags             text[] NOT NULL DEFAULT '{}',
  needs_review     boolean NOT NULL DEFAULT false,
  review_reason    text,
  -- Hash of (account, date, normalized description, amount_cents). The importer computes it.
  dedupe_key       text NOT NULL,
  -- 1..n among rows sharing a dedupe_key in the same account: identical same-day rows are real.
  occurrence_idx   integer NOT NULL CHECK (occurrence_idx >= 1),
  created_at       timestamptz NOT NULL DEFAULT now(),
  CHECK (posted_date IS NOT NULL OR needs_review),
  CHECK (transfer_pair_id IS NULL OR transfer_pair_id <> id),
  -- The database, not the importer, is what makes re-import idempotent.
  UNIQUE (account_id, dedupe_key, occurrence_idx)
);
CREATE INDEX transactions_date_idx   ON transactions (posted_date);
CREATE INDEX transactions_review_idx ON transactions (id) WHERE needs_review;
CREATE INDEX transactions_import_idx ON transactions (import_id);

CREATE TABLE merchant_rules (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  pattern        text NOT NULL,
  match_type     text NOT NULL CHECK (match_type IN ('contains','regex','exact')),
  category_id    bigint REFERENCES categories(id),
  kind           text CHECK (kind IN ('spend','income','transfer','debt_payment','investment_transfer','refund','fee','interest','unknown')),
  owner_override text CHECK (owner_override IN ('cody','partner','joint')),
  tags           text[] NOT NULL DEFAULT '{}',
  source         text NOT NULL CHECK (source IN ('seed','manual','review')),
  hit_count      integer NOT NULL DEFAULT 0 CHECK (hit_count >= 0),
  created_at     timestamptz NOT NULL DEFAULT now(),
  UNIQUE (match_type, pattern)
);

-- Entered by hand from statements; no PDF parsing.
CREATE TABLE statement_balances (
  account_id           bigint NOT NULL REFERENCES accounts(id),
  as_of                date NOT NULL,
  ending_balance_cents bigint NOT NULL,
  note                 text,
  PRIMARY KEY (account_id, as_of)
);

-- ---- grants (codyhq_ro already gets SELECT on all of the above via default privileges) --------
-- accounts, categories: owner-managed reference data; the app only reads them.
GRANT SELECT ON accounts, categories TO codyhq_app;

-- imports: importer opens a row, then finalizes counts and status.
GRANT SELECT, INSERT ON imports TO codyhq_app;
GRANT UPDATE (rows_read, rows_inserted, rows_skipped, rows_quarantined, status, notes) ON imports TO codyhq_app;

-- transactions: the importer inserts POSTED rows only (pending rows are skipped, never stored), and
-- review/categorization update classification columns only.
-- Never updatable by the app: id, account_id, raw_description, source_category, dedupe_key,
-- occurrence_idx, created_at, and also import_id, posted_date, status, amount_cents. Those four are part
-- of what dedupe_key hashes; an UPDATE would leave dedupe_key frozen at the old value, so re-importing
-- the file would insert a duplicate. A correction to them is an owner action (and must recompute
-- dedupe_key in the same statement).
GRANT SELECT, INSERT ON transactions TO codyhq_app;
GRANT UPDATE (merchant_norm, category_id, kind, owner, transfer_pair_id, tags, needs_review,
              review_reason) ON transactions TO codyhq_app;

-- merchant_rules: the review loop writes rules and the categorizer bumps hit_count.
GRANT SELECT, INSERT ON merchant_rules TO codyhq_app;
GRANT UPDATE (hit_count) ON merchant_rules TO codyhq_app;

-- statement_balances: manual entry. Corrections are an owner action.
GRANT SELECT, INSERT ON statement_balances TO codyhq_app;
