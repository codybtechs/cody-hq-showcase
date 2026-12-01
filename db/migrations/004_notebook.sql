-- 004: Notebook room type, the first (deliberate) write path of the HQ API.
-- Run by codyhq_owner via db/migrate.sh (one transaction; do not add BEGIN/COMMIT).
-- Created EMPTY. The API role codyhq_api must already exist (db/init/040_api_role.sql, or db/ensure-api-role.sh on a
-- database that predates it); if it does not, the GRANTs below fail and this whole file rolls back.
--
-- The write exception, enforced here and not only in the service code:
--   codyhq_api may INSERT and SELECT notebook_records, UPDATE four of its columns (never id, collection, created_at),
--   INSERT (and nothing else) on notebook_audit, SELECT mailbox and UPDATE mailbox.read_at. Nothing else, no DELETE,
--   no DDL. Records are soft-deleted (deleted_at); nothing in the system can remove a row but the owner.

CREATE TABLE notebook_records (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  -- A collection is declared in config/notebooks/<collection>.json; the name shape is a database rule too.
  collection text NOT NULL CHECK (collection ~ '^[a-z][a-z0-9_]{0,31}$'),
  data       jsonb NOT NULL CHECK (jsonb_typeof(data) = 'object' AND octet_length(data::text) <= 16384),
  -- Built by the API from the collection's searchable text fields; never shown to anyone.
  search     tsvector NOT NULL DEFAULT ''::tsvector,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz
);
CREATE INDEX notebook_records_search_idx ON notebook_records USING gin (search);
CREATE INDEX notebook_records_live_idx ON notebook_records (collection, created_at DESC) WHERE deleted_at IS NULL;

-- Who did what to which record, and when. Deliberately holds NO record content.
CREATE TABLE notebook_audit (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at         timestamptz NOT NULL DEFAULT now(),
  collection text NOT NULL CHECK (collection ~ '^[a-z][a-z0-9_]{0,31}$'),
  record_id  uuid NOT NULL,
  action     text NOT NULL CHECK (action IN ('create','update','delete'))
);

-- ---- grants ---------------------------------------------------------------------------------
-- codyhq_app gets nothing here: the notebook is written only through the API role. codyhq_ro reads both tables
-- through the default privileges (agents may later answer from notes; the audit has no content to leak).
GRANT SELECT, INSERT ON notebook_records TO codyhq_api;
GRANT UPDATE (data, search, updated_at, deleted_at) ON notebook_records TO codyhq_api;
GRANT INSERT ON notebook_audit TO codyhq_api;
GRANT SELECT ON mailbox TO codyhq_api;
GRANT UPDATE (read_at) ON mailbox TO codyhq_api;
