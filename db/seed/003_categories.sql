-- Seed 003: category taxonomy for the M2a deterministic categorizer.
-- NOT a migration and NOT auto-applied: review it, then apply by hand as codyhq_owner (see docs/M2A.md).
-- Idempotent: ON CONFLICT (name) DO NOTHING, so re-running changes nothing and never edits an existing row.
-- 35 categories in total (32 original + Water, Loan Payment, Loan Proceeds).
-- Reference data only. No amounts, merchants, or personal values. The names match the bank's own category
-- labels (see config/category_map.json) so the label fallback resolves without a rule.
-- grp is one of fixed|variable|income|debt|savings|business_review|transfer (table CHECK).
-- Taxes and Accounting Fees are categorized like any other row; nothing here tags them for business review.

INSERT INTO categories (name, grp, is_spend) VALUES
  -- fixed
  ('Mortgage & Rent',      'fixed',    true),
  ('Electric',             'fixed',    true),
  ('Cable & Internet',     'fixed',    true),
  ('Phone',                'fixed',    true),
  ('Insurance',            'fixed',    true),
  -- variable
  ('Groceries',            'variable', true),
  ('Restaurants',          'variable', true),
  ('Fast Food',            'variable', true),
  ('Coffee Shop',          'variable', true),
  ('Gas',                  'variable', true),
  ('Auto Parts & Service', 'variable', true),
  ('Parking',              'variable', true),
  ('Public Transportation','variable', true),
  ('Home Supplies',        'variable', true),
  ('Electronics',          'variable', true),
  ('Clothing',             'variable', true),
  ('Hair',                 'variable', true),
  ('Pharmacy',             'variable', true),
  ('Hobbies',              'variable', true),
  ('Admission & Tickets',  'variable', true),
  ('Movies & Music',       'variable', true),
  ('Membership',           'variable', true),
  ('Fees',                 'variable', true),
  ('Taxes',                'variable', true),
  ('Accounting Fees',      'variable', true),
  -- income
  ('Paycheck',             'income',   false),
  ('Interest',             'income',   false),
  -- debt
  ('Credit Card Payment',  'debt',     false),
  -- transfer
  ('Transfer',             'transfer', false),
  ('Card Payment Received','transfer', false),
  -- savings
  ('Retirement',           'savings',  false),
  -- added in m2a-categories (appended; re-applying the seed as owner inserts only these)
  ('Water',                'fixed',    true),
  ('Loan Payment',         'debt',     true),
  ('Loan Proceeds',        'transfer', false),
  -- explicit fallback
  ('Uncategorized',        'variable', true)
ON CONFLICT (name) DO NOTHING;
