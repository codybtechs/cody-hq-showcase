-- 005: bills and payment confirmations read from Cody's Gmail (docs/BILLS.md).
-- Run by codyhq_owner via db/migrate.sh (one transaction; do not add BEGIN/COMMIT).
-- Created EMPTY. Rows are written only by tools/bills_mail.py as codyhq_app. This table is a record of what billers
-- SAID in email; it is never joined into transactions, so an emailed payment can never double-count a bank CSV row.
-- No raw email text is stored: only the biller slug, the kind, amounts in cents, dates and the Gmail message id
-- (the dedupe key). Nothing here pays, schedules or moves money.

CREATE TABLE bills (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  -- Gmail's own message id (hex). One email is one row, ever: re-running the importer cannot duplicate.
  gmail_message_id text NOT NULL UNIQUE CHECK (gmail_message_id ~ '^[0-9a-f]{8,32}$'),
  biller           text NOT NULL CHECK (biller ~ '^[a-z][a-z0-9_]{1,39}$'),
  kind             text NOT NULL CHECK (kind IN ('bill','payment')),
  amount_cents     bigint CHECK (amount_cents >= 0),
  minimum_cents    bigint CHECK (minimum_cents >= 0),
  due_date         date,
  event_date       date NOT NULL,
  paid_by          bigint REFERENCES bills(id),
  needs_review     boolean NOT NULL DEFAULT false,
  review_reason    text CHECK (length(review_reason) <= 120),
  created_at       timestamptz NOT NULL DEFAULT now(),
  CHECK (kind = 'bill' OR (due_date IS NULL AND minimum_cents IS NULL AND paid_by IS NULL)),
  CHECK (amount_cents IS NOT NULL OR needs_review),
  CHECK (paid_by IS NULL OR paid_by <> id)
);
CREATE INDEX bills_biller_kind_idx ON bills (biller, kind, event_date);
CREATE INDEX bills_open_idx ON bills (due_date) WHERE kind = 'bill' AND paid_by IS NULL;

-- ---- grants ---------------------------------------------------------------------------------
-- The importer (codyhq_app) appends rows and may only link a bill to the payment that covered it, or flag a row for
-- review. What a biller said (amounts, dates, message id) is never updatable. No DELETE anywhere.
-- codyhq_ro reads it through default privileges (db/init/020), which the ledger snapshot exporter uses.
GRANT SELECT, INSERT ON bills TO codyhq_app;
GRANT UPDATE (paid_by, needs_review, review_reason) ON bills TO codyhq_app;
