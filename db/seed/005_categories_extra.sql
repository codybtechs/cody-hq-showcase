-- Seed 005: three more categories on top of seed 003 (m2c).
-- NOT a migration and NOT auto-applied: review it, then apply by hand as codyhq_owner (see docs/M2A.md).
-- Idempotent: ON CONFLICT (name) DO NOTHING, so re-running changes nothing and never edits an existing row.
-- Reference data only. No amounts, merchants, or personal values.
-- grp is one of fixed|variable|income|debt|savings|business_review|transfer (table CHECK).

INSERT INTO categories (name, grp, is_spend) VALUES
  ('General Merchandise', 'variable', true),
  -- card points / cash-back credits; used together with kind = 'refund'
  ('Rewards',             'income',   false),
  -- Cash App payouts and other small side payments
  ('Side Income',         'income',   false)
ON CONFLICT (name) DO NOTHING;
