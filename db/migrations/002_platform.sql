-- 002: platform tables (audit log, manifest, settings, mailbox, incidents, homestead).
-- Created EMPTY. No seed rows here: seeding is a separate, reviewed step.
-- Run by codyhq_owner via db/migrate.sh (one transaction; do not add BEGIN/COMMIT).

-- The exact text sent to the Anthropic API, always. Append-only for every role but the owner.
CREATE TABLE payload_log (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  ts         timestamptz NOT NULL DEFAULT now(),
  purpose    text NOT NULL,
  payload    text NOT NULL,
  bytes      integer NOT NULL CHECK (bytes >= 0),
  model      text NOT NULL,
  tokens_in  integer CHECK (tokens_in >= 0),
  tokens_out integer CHECK (tokens_out >= 0),
  cost_micro bigint CHECK (cost_micro >= 0)
);
CREATE INDEX payload_log_ts_idx ON payload_log (ts);

CREATE TABLE departments (
  id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  slug    text NOT NULL UNIQUE,
  name    text NOT NULL,
  enabled boolean NOT NULL DEFAULT true,
  sprite  text,
  map_x   integer,
  map_y   integer
);

CREATE TABLE agents (
  id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  department_id      bigint NOT NULL REFERENCES departments(id),
  slug               text NOT NULL UNIQUE,
  name               text NOT NULL,
  enabled            boolean NOT NULL DEFAULT true,
  budget_cents_month integer NOT NULL DEFAULT 0 CHECK (budget_cents_month >= 0),
  spent_cents_month  integer NOT NULL DEFAULT 0 CHECK (spent_cents_month >= 0),
  model_tier         text NOT NULL DEFAULT 'cheap' CHECK (model_tier IN ('cheap','standard','strong'))
);

-- Includes global_off.
CREATE TABLE settings (
  key   text PRIMARY KEY,
  value text NOT NULL
);

CREATE TABLE mailbox (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  ts            timestamptz NOT NULL DEFAULT now(),
  source        text NOT NULL,
  severity      text NOT NULL CHECK (severity IN ('info','warn','crit')),
  title         text NOT NULL,
  body_scrubbed text NOT NULL DEFAULT '',
  read_at       timestamptz,
  link          text
);
CREATE INDEX mailbox_unread_idx ON mailbox (ts) WHERE read_at IS NULL;

CREATE TABLE incidents (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  ts               timestamptz NOT NULL DEFAULT now(),
  agent            text NOT NULL,
  job              text NOT NULL,
  error_class      text NOT NULL,
  fingerprint      text NOT NULL,
  count            integer NOT NULL DEFAULT 1 CHECK (count >= 1),
  status           text NOT NULL DEFAULT 'open' CHECK (status IN ('open','ack','resolved')),
  summary_scrubbed text NOT NULL DEFAULT ''
);
-- One unresolved incident per fingerprint: dedupe is a database rule, not caller discipline.
CREATE UNIQUE INDEX incidents_open_fingerprint_idx ON incidents (fingerprint) WHERE status <> 'resolved';

CREATE TABLE homestead_features (
  id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  type     text NOT NULL,
  label    text NOT NULL,
  size     text,
  status   text NOT NULL CHECK (status IN ('built','planned')),
  added_on date,
  map_x    integer,
  map_y    integer
);

-- ---- grants ---------------------------------------------------------------------------------
-- payload_log holds merchant text exactly as sent. Agents (codyhq_ro) must not read it by default;
-- the API's audit view will go through codyhq_app. The app can append and fill in usage numbers,
-- but never alter or remove what was sent.
REVOKE SELECT ON payload_log FROM codyhq_ro;
GRANT SELECT, INSERT ON payload_log TO codyhq_app;
GRANT UPDATE (tokens_in, tokens_out, cost_micro) ON payload_log TO codyhq_app;

-- Manifest: structure is owner-managed. The app can flip kill switches and record spend, but cannot
-- change a budget or the manifest shape.
GRANT SELECT ON departments, agents, homestead_features TO codyhq_app;
GRANT UPDATE (enabled) ON departments TO codyhq_app;
GRANT UPDATE (enabled, spent_cents_month) ON agents TO codyhq_app;

GRANT SELECT, INSERT ON settings TO codyhq_app;
GRANT UPDATE (value) ON settings TO codyhq_app;

GRANT SELECT, INSERT ON mailbox TO codyhq_app;
GRANT UPDATE (read_at) ON mailbox TO codyhq_app;

GRANT SELECT, INSERT ON incidents TO codyhq_app;
GRANT UPDATE (count, status, summary_scrubbed) ON incidents TO codyhq_app;
