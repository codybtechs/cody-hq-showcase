-- Seed 006: three more categories on top of seeds 003 and 005 (m2c-categories-2). 38 -> 41.
-- NOT a migration and NOT auto-applied: review it, then apply by hand as codyhq_owner (see docs/M2A.md).
-- Idempotent: ON CONFLICT (name) DO NOTHING, so re-running changes nothing and never edits an existing row.
-- Reference data only. No amounts, merchants, or personal values.

INSERT INTO categories (name, grp, is_spend) VALUES
  ('Medical',   'variable', true),
  ('Pets',      'variable', true),
  ('Donations', 'variable', true)
ON CONFLICT (name) DO NOTHING;
