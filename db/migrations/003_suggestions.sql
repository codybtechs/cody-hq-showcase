-- 003: model-assisted classification suggestions (M2b) and per-sign merchant rules.
-- Run by codyhq_owner via db/migrate.sh (one transaction; do not add BEGIN/COMMIT).
-- Created EMPTY. A suggestion is never applied by anything but a reviewed accept, which writes a
-- merchant_rules row that tools/categorize.py then applies. The classifier cannot touch transactions.

CREATE TABLE category_suggestions (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  transaction_id bigint NOT NULL REFERENCES transactions(id),
  category_id    bigint NOT NULL REFERENCES categories(id),
  kind           text CHECK (kind IN ('spend','income','transfer','debt_payment','investment_transfer','refund','fee','interest','unknown')),
  -- A 0..1 model score, not money.
  confidence     numeric(3,2) CHECK (confidence >= 0 AND confidence <= 1),
  rationale      text CHECK (length(rationale) <= 120),
  model          text NOT NULL,
  payload_log_id bigint REFERENCES payload_log(id),
  status         text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted','rejected')),
  created_at     timestamptz NOT NULL DEFAULT now(),
  reviewed_at    timestamptz,
  UNIQUE (transaction_id, model)
);
CREATE INDEX category_suggestions_pending_idx ON category_suggestions (transaction_id) WHERE status = 'pending';

-- A rule with a sign only matches rows of that sign (e.g. a refund from a merchant that is normally spend).
ALTER TABLE merchant_rules ADD COLUMN amount_sign text CHECK (amount_sign IN ('positive','negative'));

-- ---- grants ---------------------------------------------------------------------------------
-- The classifier (codyhq_app) appends suggestions; the review tool flips status. Content columns are
-- never updatable. No DELETE anywhere. Agents (codyhq_ro) can read them.
GRANT SELECT, INSERT ON category_suggestions TO codyhq_app;
GRANT UPDATE (status, reviewed_at) ON category_suggestions TO codyhq_app;
GRANT SELECT ON category_suggestions TO codyhq_ro;
