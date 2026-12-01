# HQ API

The first Cody HQ API service: notebook records and the mailbox read mark. Browser -> nginx -> `codyhq-api` -> Postgres.
The browser never talks to Postgres or n8n, and the API never talks to anything outside the compose network (no Anthropic,
no web, no other host).

Code: `api/` (Python 3.12, WSGI under gunicorn, `hq_api/`). Container `codyhq-api`, built from `api/Dockerfile`, no published
port, on `codyhq-net` only. nginx proxies `/api/` to it (`nginx/nginx.conf`).

## The write exception

CLAUDE.md rule 1 says agents are read-only, and everything else in HQ still is. The notebook is the one place a person types
notes into HQ, so this service is allowed to write, and ONLY this:

| It may | Table | How |
|---|---|---|
| insert a record | `notebook_records` | `INSERT` |
| change a record's content | `notebook_records` | `UPDATE (data, search, updated_at, deleted_at)` |
| delete a record | `notebook_records` | soft only: sets `deleted_at`. There is no `DELETE` anywhere |
| note that it did | `notebook_audit` | `INSERT` only (collection, record id, action, time; **no record content**) |
| mark a mailbox message read | `mailbox` | `SELECT`, and `UPDATE (read_at)` |

Mailbox rows are not created here: tools insert them as `codyhq_app` (`tools/mailbox.py`, `docs/MAILBOX.md`), which already had
`INSERT` on `mailbox`. The inbox in the browser (`web/inbox.js`) is the client of the two mailbox endpoints below.

It never touches `transactions`, `accounts`, `categories`, `merchant_rules`, `imports`, `statement_balances`, `payload_log`,
`settings`, `agents`, `departments`, `incidents` or any other money or account data, and it never calls an external service.

This is enforced in three places, so a bug in one cannot widen it:

1. **The database role.** `codyhq_api` (created by `db/init/040_api_role.sql`) is a plain login: not superuser, no createdb,
   no createrole, no replication, no bypassrls, no DDL, no `TEMP`, statement timeout 10 s. Its table privileges are exactly
   the five rows above, granted in `db/migrations/004_notebook.sql`; it has no privilege on any other table or on any
   sequence. `id`, `collection` and `created_at` of a record cannot be updated by it. Proven on the VPS by
   `tests/api/roles_api.sh` (about 60 checks: a catalog sweep of every public table, the exact privileges on the three, and real
   statements that must fail) and statically by `tests/m1/test_schema_static.py`.
2. **The code.** `hq_api/store.py` has no delete and no other table; `hq_api/pg.py` contains only statements on the three
   tables; `tests/api/test_app.py` scans it (no `DELETE`, `TRUNCATE`, `ALTER`, `CREATE`, `GRANT`, no other table name, every
   `UPDATE` names only granted columns) and scans every module for network clients and process calls.
3. **The API surface.** Strict schemas (below), a CSRF guard on every write, and rate limits.

## Trust boundary

There is **no authentication token**. The tailnet is the trust boundary: the site is published on the Tailscale address only
(`docker-compose.yml`), and nginx answers nothing else. Anyone on the tailnet can read and write the notebook. (The unused
`CODYHQ_API_TOKEN` in `.env` is not read by this service.)

What the service does defend against, because a tailnet does not stop it:

- **A malicious web page in your own browser** (CSRF). Every write (`POST`, `PATCH`, `DELETE`) must carry
  `X-HQ-Client: web` and an `Origin` whose scheme is http or https and whose host:port equals the request's `Host` header
  (and `Sec-Fetch-Site`, when present, must be `same-origin` or `none`). A cross-site page cannot set the custom header
  without a CORS preflight, and the service sends no CORS headers.
- **DNS rebinding.** The `Host` header must be an IP address, `localhost`, a single-label tailnet name or `*.ts.net`
  (or one of `HQ_ALLOWED_HOSTS`, comma separated, if set); anything else is refused with 421 on every route.
- **Floods.** nginx `limit_req` (10 r/s, burst 20) and a per-address token bucket in the service (240 reads and 60 writes a
  minute). nginx puts the client address in `X-Real-IP`; only nginx can reach the container.
- **Large or odd bodies.** 32 KB at nginx (`client_max_body_size`) and in the service, JSON only, no `NaN` or `Infinity`,
  16 KB per record after cleaning.

Hook for later: `hq_api.app.identity()` reads the Tailscale identity header (`Tailscale-User-Login`) when
`HQ_TRUST_TAILSCALE_HEADERS=1` and puts it in the log line. It is off by default, and nginx clears that header on the way in
(a client can never supply it), so turning it on needs a deliberate change: put `tailscale serve` in front, or have nginx set
the header from a source it trusts. Nothing scopes data by user yet.

## Endpoints

All responses are JSON with `Cache-Control: no-store`. Errors look like `{"error": {"code": "...", "fields": [...]}}`; they
name fields and codes, **never echo a value the client sent**, never include SQL, parameters, paths or credentials, and an
unexpected failure returns only `{"code": "internal", "id": "<request id>"}`.

| Method and path | What |
|---|---|
| `GET /api/health` | `{"status": "ok"|"degraded", "db": "up"|"down"}`; 200 either way (the process is up even when the database is not) |
| `GET /api/collections` | the schemas of every collection (so the UI builds forms from them) |
| `GET /api/homestead` | coordinates for the local sun and moon calculation: `config/homestead.local.json` (gitignored), else the committed placeholder `config/homestead.example.json` with `"placeholder": true`, else `{"configured": false}`. Read-only |
| `GET /api/notebook/<collection>?q=&limit=&offset=` | live records, newest by the collection's sort field; `q` is a full-text search over the searchable fields; `limit` 1 to 100 (25), `offset` 0 to 100000 |
| `GET /api/notebook/<collection>/<id>` | one record |
| `POST /api/notebook/<collection>` | create. 201 with the record |
| `PATCH /api/notebook/<collection>/<id>` | change fields: keys you send replace, `null` clears an optional field; the merged record is re-validated |
| `DELETE /api/notebook/<collection>/<id>` | soft delete: the record disappears from lists, search and reads; the row stays |
| `GET /api/mailbox?unread=1&limit=` | mailbox messages, newest first |
| `POST /api/mailbox/<id>/read` | set `read_at` (idempotent). Nothing else about a message can change |

Status codes: 400 validation or bad query, 403 CSRF guard, 404 unknown collection or record, 405 wrong method (with `Allow`),
411/413/415 body rules, 421 bad `Host`, 429 rate limited (with `Retry-After`), 503 the database is unavailable.
An unknown collection is always 404.

## Collections

`config/notebooks/<collection>.json`, read-only into the container. The service **refuses to start** on a bad file. Each field:
`name` (lower snake case), `type` (`text`, `number`, `date`, `select`, `bool`, `multiline`, and `list` of nested scalar
fields), `label`, `required`, `searchable`, and per type `options` (select), `max_length` and `pattern` (text, multiline),
`min`, `max`, `integer` (number), `max_items` and `item_fields` (list), `placeholder`, `help`. A collection has `title`,
`description`, `building` and `sort` (a date, text or number field).

Payloads are validated strictly: unknown fields are rejected, types are exact (a number is not a string), dates are real
calendar dates, selects must be one of the options, text is capped (200, multiline 4000, never above 1000 and 8000), control
characters (including NUL, which jsonb cannot store) are rejected, and the cleaned record must fit 16 KB. Errors name the field
(`sightings[0].species`) and a code (`required`, `too_long`, `not_an_option`, ...).

`search` is a tsvector the API builds from the searchable fields only (English configuration, GIN index) and stores in the
row; it is never returned.

The first collection is `sits` (Deer blind): the stand list is the `options` of its `stand` field, edit it in the file and
restart the container.

## Deploy (on the VPS, in this order)

```
cd /opt/codyhq
scripts/gen-env.sh --add-missing          # appends CODYHQ_API_DB_PASSWORD to .env if it is not there; prints names only
docker compose up -d codyhq-postgres      # recreates the container with the new env (the data volume is kept)
db/ensure-api-role.sh                     # creates the codyhq_api login (or rotates its password); idempotent
db/migrate.sh apply                       # migration 004: tables, indexes, and the role's grants
codyhq-test schema && codyhq-test api     # grants proof: every check must PASS
docker compose up -d --build codyhq-api codyhq-web
```

`nginx/nginx.conf` is a single-file bind mount, so after a `git pull` that changes it, `nginx -s reload` is not enough (the container
still sees the old inode). Recreate the container: `docker compose up -d --force-recreate codyhq-web`.

On a brand-new volume the init scripts create the role themselves (`db/init/00-bootstrap.sh` runs `040_api_role.sql`), so
only the migration and the last two steps apply. If a step fails, stop: the migration is atomic (it rolls back if the role is
missing), the role has no privileges until the migration runs, and nginx serves the rest of the site whether or not the API
container is up (`resolver` plus a variable upstream: a down API is a clean 503 JSON, never an nginx failure).

The container runs as an unprivileged user and reads `config/` through a read-only mount, so the files there must be readable by others (`chmod 644 config/homestead.local.json config/notebooks/*.json`). An unreadable collection file stops the service with a clear error; an unreadable `homestead.local.json` silently falls back to the flagged placeholder.

Put your coordinates in `config/homestead.local.json` (copy `config/homestead.example.json`; it is gitignored, so it never
reaches git). The placeholder is a made-up location, flagged in the UI.

## Logs

One JSON line per request on stderr: time, request id, method, path (**no query string**: search words are note content),
status, milliseconds, client address. nginx logs `/api/` with `$uri`, not the query. No record content, request body or secret
is logged anywhere, and the database does not log statements (`log_min_error_statement=panic`).

## Tests

- `python3 -m unittest discover -s tests/api` runs everything below (the browser one needs `PLAYWRIGHT_CORE` and a browser,
  else it skips with the reason): `test_schema.py` (strict validation), `test_app.py` (endpoints over the in-memory store, CSRF
  and Host guards, soft delete, audit, rate limit, outage, no leaks, what the code can touch), `test_infra.py` (compose, nginx,
  db init, env script, gitignore), `test_ui_static.py`, `skycalc_test.js` (sun and moon against known dates), and
  `browser_blind.js` (the Deer blind and the notebook room at 400, 1100 and 1920 against the real service code). The inbox has its
  own tests in `tests/mailbox/` (`docs/MAILBOX.md`).
- `tests/api/test_gen_env.sh` (offline) tests the env script.
- `tests/api/roles_api.sh` (VPS, via `codyhq-test api`) is the grants proof.
- The unit tests use `MemoryStore`, a fake behind the same interface as `PgStore`; nothing in them needs Postgres.
  **`PgStore` itself is not exercised by any test I could run without Docker**: its statements are checked by the static scan
  and by `roles_api.sh` for what the role may do, but the first real insert is on the VPS.
