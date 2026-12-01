# Cody HQ

A self-hosted, privacy-first "life HQ" that runs on a small VPS. It imports bank and card exports, reads bill emails, categorizes spending with rules first and a budget-capped LLM second, collects weather for a hunting log, and raises its own alerts. Everything is reachable only over a private Tailscale network, every agent is read-only by default, and the database enforces that with least-privilege roles.

The interface is a pixel-art homestead: each building is a life domain (Finance barn, Farmhouse mailbox, Deer blind, Market stall) and each room inside holds one agent.

![Cody HQ homestead view](docs/screenshots/homestead.png)

> This is a sanitized public copy of a private project. Names, hosts, billers, banks and locations have been replaced with placeholders, and all data in tests and fixtures is synthetic.

## Architecture

```mermaid
flowchart LR
    subgraph Client["Phone or PC on the tailnet"]
        B[Browser PWA]
    end

    subgraph VPS["VPS: Docker Compose project codyhq, bound to the Tailscale IP only"]
        N[codyhq-web<br/>nginx: static site + /api/]
        A[codyhq-api<br/>Python WSGI on gunicorn]
        P[(codyhq-postgres<br/>Postgres 16)]
        W[codyhq-n8n<br/>workflows]
    end

    subgraph Host["Host cron and systemd timers"]
        I[importer<br/>CSV and PDF statements]
        C[categorize + classify<br/>rules, then LLM]
        G[bills_mail<br/>Gmail read-only]
        X[export_snapshot<br/>ledger.json]
        WX[weather_snapshot<br/>NWS collector]
        H[health check<br/>out-of-band email]
        K[backup<br/>pg_dump to age]
    end

    B -->|HTTP over Tailscale| N
    N --> A
    A -->|notebook + mailbox read mark only| P
    I --> P
    C --> P
    G -->|bills table only| P
    P --> X -->|static JSON| N
    WX -->|read-only mount| N
    C -.->|scrubbed merchant, amount, date| LLM[(Anthropic API<br/>capped workspace)]
    G -.->|OAuth, gmail.readonly| GM[(Gmail API)]
    WX -.-> NWS[(api.weather.gov)]
    H -.->|SMTP| M[(Alert inbox)]
    K -->|encrypted .age files| OFF[(Off-box copy)]
    W --> P
```

The browser never talks to Postgres or n8n. Most of the UI reads exported JSON snapshots served as static files; the small API exists only for the few things a browser must write (notebook records and marking mail read).

## Features

**Finance barn (ledger)**
- Pluggable import adapters for bank CSV exports, credit card CSV exports and text extracted from PDF statements. Columns are matched by header name, never position, and an unexpected header is refused.
- Idempotent imports: every row gets a SHA-256 dedupe key, so re-importing a file changes nothing.
- Reconciliation against statement balances, so missing or duplicated rows show up as a number, not a hunch.
- Rules-first categorizer (bank labels and merchant rules), then a model-assisted classifier for what is left. Model output only lands in a suggestions table; nothing is applied until a human accepts it through a review CLI, which also writes new merchant rules.
- Cost controls: per-agent monthly budgets checked before every call, a hard spend cap on the API workspace, and a payload audit log that records exactly what was sent.
- Payload scrubbing before any API call: only merchant, amount and date leave the box, with long digit runs and person names stripped.
- Dashboard cards for cash flow, budget pace and debt payments, plus a privacy blur on dollar amounts.

**Bills from email**
- A read-only Gmail importer (OAuth scope `gmail.readonly`) that turns biller emails into bill and payment rows using a declarative rules file (sender, subject and body regexes).
- Trusts only Gmail's own top authentication header, so a spoofed sender cannot create a bill. Paces its reads and retries on rate limits.

**Farmhouse mailbox**
- One inbox for every notification the system produces: imports, classifier runs, failed exports, stale snapshots.
- Rows are scrubbed, deduplicated and capped per source per day before insert.

**Deer blind**
- A notebook room (JSONB records with Postgres full-text search) for hunting sit logs.
- A host-side collector for National Weather Service data (nearest station, hourly forecast) written as a snapshot file, so the API itself never calls the internet.
- Sunrise, sunset and moon phase computed locally in the browser.

**Market stall**
- A read-only window onto a separate paper-trading bot. A host cron writes one JSON snapshot; nginx exposes exactly that one file through a read-only mount. No keys or connections to the bot ever enter this stack, and account numbers are masked in the UI.

**Operations**
- Tailscale-only exposure: every published port binds to the tailnet address, never `0.0.0.0`.
- Least-privilege Postgres roles (owner, app, read-only, API), each proven by role tests that try and fail to do what they should not.
- A migration runner that lints, applies each file in one transaction and refuses to run if an applied migration was edited.
- Nightly encrypted backups (`pg_dump` piped through `age` to a public key; the private key never lives on the server) and a restore drill script that proves a backup actually restores.
- An out-of-band health check on a systemd timer that emails when containers, backup freshness or disk space go wrong, so an n8n outage can still be reported.
- A deploy path built for review: a restricted `codyhq-deploy` user may only run whitelisted wrappers through sudoers with exact argument lists, and the root-only `codyhq-apply` shows the full diff, runs the secret scanner on incoming commits and requires the full commit hash to be typed.
- A dependency-free secret scanner (`scripts/secret-scan.py`) used as a pre-commit hook and over the whole history. It reports file, line and rule, never the matched value.
- Container images pinned by version, Python wheels pinned by hash (`pip install --require-hashes`), and the API container runs unprivileged with a read-only root filesystem.

## Tech stack

| Area | Tools |
|---|---|
| Runtime | Linux VPS, Docker Compose, systemd timers, cron |
| Network | Tailscale (tailnet-only), nginx |
| Data | PostgreSQL 16 (JSONB, tsvector full-text search, role-based grants) |
| Backend | Python 3.12 (stdlib-first), gunicorn, psycopg 3 |
| Automation | n8n, Bash |
| AI | Anthropic Messages API, budget-capped and audited |
| Frontend | Vanilla JavaScript, canvas and SVG, self-hosted fonts, mobile-first |
| Security | age encryption, sudoers whitelisting, custom secret scanner, payload scrubbing |
| Testing | Python `unittest` (about 580 tests), Node assertion suites, Bash suites for roles, migrations and ops wrappers |

## Repository layout

```
api/        HQ API (WSGI app, schema validation, rate limiting, Postgres store)
backup/     encrypted backup and restore drill, systemd units
config/     import adapters, biller rules, category map, notebook schemas, examples
db/         init scripts, numbered migrations, reviewed seed data
docs/       design plan and one spec per module
health/     out-of-band health check and email alert
importer/   CSV and PDF statement import, reconciliation
nginx/      site config
ops/        install script, deploy wrappers, sudoers policy
scripts/    env generator, secret scanner
tests/      unit, role, migration, render and ops tests
tools/      categorizer, classifier, review CLI, exporters, mailbox, bills and weather collectors
web/        the homestead UI
```

## Running it

Requirements: a Linux host with Docker and the Compose plugin, Tailscale, Python 3.12, `age` and `openssl`.

```bash
# 1. Get the code onto the host
sudo git clone <this repo> /opt/codyhq && cd /opt/codyhq

# 2. Generate the env file with random secrets (prints names only, never values)
sudo TAILSCALE_IP="$(tailscale ip -4)" scripts/gen-env.sh
#    then fill in the MAIL_* values, ALERT_TO and ANTHROPIC_API_KEY in /opt/codyhq/.env by hand

# 3. Put your backup public key in place (generate the key pair on another machine)
age-keygen -o codyhq-backup.key
echo "age1...your public key..." | sudo tee backup/age.pub

# 4. Start the stack and apply migrations
sudo docker compose up -d
sudo db/migrate.sh apply

# 5. Optional: your coordinates for the sun, moon and weather cards
sudo cp config/homestead.example.json config/homestead.local.json
```

The site is then served on `http://<tailscale-ip>:5680`. Module specific setup (the Gmail OAuth client, cron lines, the classifier budget) is in each spec under `docs/`.

Run the tests (the unit suites need no database):

```bash
for t in tests/*/test_*.py; do python3 -I -B "$t" || break; done
python3 -B -m unittest discover -s tests/api
node tests/market/market_render_test.js
bash tests/ops/test_wrappers.sh
```

## What this demonstrates

- **Linux and container administration:** a multi-service Compose stack with healthchecks, pinned images, tailnet-only networking and systemd timers.
- **Security by default:** private-network-only exposure, least-privilege database roles that are tested, encrypted backups with a restore drill, secret scanning in the commit and deploy path, and DNS rebinding and cross-site request defences on the API.
- **Automation:** scheduled collectors and importers, email parsing, n8n workflows and health checks that alert out of band.
- **Data handling:** idempotent imports, reconciliation, guarded migrations, and a strict rule that sensitive data is scrubbed and logged before it ever reaches an outside API.
- **Responsible AI integration:** the model suggests and a human approves; budgets, spend caps and an audit log keep it cheap and accountable.
- **Testing and documentation:** every module ships with a written spec and tests, including tests that prove what the system refuses to do.

## Design docs

Start with [`docs/PLAN.md`](docs/PLAN.md), then [`docs/BUILDINGS.md`](docs/BUILDINGS.md) for what is operable today. Each module has its own spec: [API](docs/API.md), [bills](docs/BILLS.md), [mailbox](docs/MAILBOX.md), [market stall](docs/MARKET.md), [ledger snapshot](docs/SNAPSHOT.md), [weather](docs/WEATHER.md), [categorizer](docs/M2A.md) and [classifier](docs/M2B.md). [`CLAUDE.md`](CLAUDE.md) holds the guardrails given to AI coding agents working on the repo.

Art and font licences are listed in [`ASSETS.md`](ASSETS.md).
