-- Seed 004: the Finance department and the categorizer agent row used by tools/classify.py (M2b).
-- NOT a migration and NOT auto-applied: review it, then apply by hand as codyhq_owner (see docs/M2B.md).
-- Idempotent: ON CONFLICT DO NOTHING, so re-running never resets a budget Cody has set.
-- budget_cents_month is deliberately 0: classify.py refuses to call the API until Cody sets a budget
-- with an owner UPDATE (docs/M2B.md step 3). The app role cannot change a budget.

INSERT INTO departments (slug, name, enabled) VALUES
  ('finance', 'Finance barn', true)
ON CONFLICT (slug) DO NOTHING;

INSERT INTO agents (department_id, slug, name, enabled, budget_cents_month, model_tier)
SELECT d.id, 'categorizer', 'Ledger categorizer', true, 0, 'cheap'
FROM departments d WHERE d.slug = 'finance'
ON CONFLICT (slug) DO NOTHING;
