# Buildings: what is operable today

Source of the list: `docs/PLAN.md` sections 4, 7 and 8. Status is read from the repo as it is on this branch, not
from the plan.

- **operable**: works end to end on real data today (data in, a tool that reads it, something Cody can see).
- **stub**: something is in the repo (table, door, label, sample UI) but no real data path runs through it.
- **not started**: named in the plan only.

Two facts that shape every row:

1. **There is one small API service, for the notebook only.** The ledger and the Market stall are still static files behind
   nginx: the browser reads exported JSON (`web/data/ledger.json`, and for the Market stall `data/market_snapshot.json`
   served from a read-only mount) and never touches Postgres or n8n. The API (`api/`, `docs/API.md`, container `codyhq-api`,
   reached only through nginx at `/api/`) is a deliberate, narrow write exception: it writes notebook records and the
   mailbox read mark and nothing else. Any other building that needs live data still needs either another exporter in
   `tools/` (the cheap path, same pattern as `export_snapshot.py`) or a new reviewed addition to that API.
2. **Agents are read-only and cheap by design.** Nothing here proposes an agent that writes outside `category_suggestions`,
   `mailbox` or `incidents`, and none that moves money. The notebook API is not an agent: it is the browser's own save button, limited by its database role to the notebook tables.

## Table

| Building / room | Status | What its agent(s) would read | Smallest change to make it operable |
|---|---|---|---|
| **Finance barn: Ledger room** | **operable** | `transactions`, `categories`, `merchant_rules`, `accounts`, `statement_balances`, `payload_log`. Agent `categorizer` (rules first, then `tools/classify.py`, review via `tools/review_suggestions.py`). | Already works: CSV and PDF statement import, reconcile, rules categorizer, model classifier with a review loop, snapshot export, dashboard with Cash flow, Budget pace and Debt cards. Not verified live: the classifier against the real API after the thinking-off fix, and scratch-Postgres suites (no docker on the dev machine). |
| **Farmhouse: mailbox** | **operable** | `mailbox` rows (`source`, `severity`, `title`, `body_scrubbed`, `read_at`, `link`). It aggregates; it has no model agent. | Built, no migration: `tools/mailbox.py` (scrub, dedupe, daily cap, INSERT as `codyhq_app`) is called by the categorizer, classifier, snapshot export, the weather cron line and `tools/mailbox_watch.py` (stale snapshots, hourly cron). The inbox in `web/index.html` (`web/inbox.js`) reads `GET /api/mailbox` and marks read through `POST /api/mailbox/<id>/read`; the sample list is gone. Deviation from the earlier plan: no `mailbox.json` exporter, because the API already serves the list and the read mark. Not wired yet: the importer and the Handyman `incidents` callers. See `docs/MAILBOX.md`. |
| **Farmhouse: Cody's desk** | not started | Nothing yet. Would read `agents`, `departments`, `settings` (budgets, kill switches) and the month's `payload_log` cost. | A read-only "spend and switches" card from a small exporter. Switches stay owner-set; the UI only displays them. |
| **Finance barn: Budget Office** | **stub** | `transactions` by group per month (already exported as `spend_by_group`), plus targets. | The locked door and the Budget pace card exist; the card compares to the 3-month average, not a target. Add a `budgets` table (`grp`, `monthly_cents`, owner-set), a small owner CLI to set it, export it, and let the card compare to the target when one exists. One migration, one CLI, one card tweak. |
| **Finance barn: Debt Desk** | **stub** | `transactions` of kind `debt_payment` and category Loan Payment (now exported as `debt_monthly`), `statement_balances`, plus owner-entered APR and minimums. | The locked door and the Debt payments card exist (payments only: no balances, no rates, no payoff). Add a `debts` table (name, APR, minimum; owner-set), compute payoff scenarios locally in Python (avalanche and snowball: no model needed), export them, add a card. The model is not required here. |
| **Finance barn: Vault (net worth)** | not started | `statement_balances` plus manually entered asset values. | Locked door only. Needs a balance-history export and a `manual_assets` table (owner-set). Caveat: only imported accounts count, so it must say so on the card. |
| **Kitchen** | not started | Recipe notebook collection (JSONB, full-text). A cookbook agent would answer only from retrieved recipes. | Needs the notebook room type first (below), then a recipes collection. |
| **Greenhouse** | not started | Garden log collection (crop, bed, planting, harvest, notes); NWS frost alerts. | Notebook room type, then a `garden` collection; frost alerts need one n8n workflow reading the public NWS feed into `mailbox`. |
| **Deer blind** | **operable** (notebook, sun and moon, weather) | A notebook collection `sits` (date, times, stand, wind, temp, sightings, shot, harvest and general notes) in `notebook_records`, through the HQ API; sunrise, sunset and moon phase are computed in the browser (`web/skycalc.js`) from `config/homestead.local.json`; wind, temperature and pressure for the sit log and the 12-hour strip come from a snapshot file that a host cron writes from the nearest NWS station (`tools/weather_snapshot.py`, `docs/WEATHER.md`; the API still calls nothing external). | Built: a building you enter like the barn (`web/blind.js`, art to be redone), the generic Notebook card (`web/notebook.js`), the `sits` schema (`config/notebooks/sits.json`) and the API (`docs/API.md`). Needs the VPS steps in `docs/API.md` (role, migration 004, `docker compose up -d --build`) and your coordinates in `config/homestead.local.json`; until then the card says the API is not reachable and the sun and moon use a flagged placeholder. Weather needs the cron from `docs/WEATHER.md`; until the first snapshot exists the card says so, and "Fill from current conditions" does nothing (wind and temperature can always be typed). It never states season dates or rules; it links to the Michigan DNR hunting page. |
| **Garage and house binder** | not started | Binder collection (manuals, warranties, service dates). | Notebook room type plus a `binder` collection; reminders write to `mailbox`. |
| **Workshop (rod building)** | not started | Build log and parts collection. | Notebook room type plus a `builds` collection. |
| **Tower (network and home projects)** | not started | Project notes collection. | Notebook room type plus a `projects` collection. |
| **Gym (food and workouts)** | not started | Workout and food log. | Notebook room type plus two collections. Highest personal-data sensitivity of the non-finance rooms: keep it out of any API payload by default. |
| **Market stall (trading views)** | **stub** | A JSON snapshot of a separate paper-trading bot, dropped on the host at `/opt/codyhq/data/market/market_snapshot.json`. HQ only reads it (read-only mount, one nginx path). | HQ side is built: a building you walk into like the barn (iris entry, isometric interior in `web/stall.js`, props that read the snapshot, crew of five bot jobs, side panels, detail views in `web/market.js`; see `docs/MARKET.md`). Field mapping follows the bot's real response shapes. Not operable until the host cron writes the file (then check the first real snapshot's keys). No keys enter HQ, no live connection, no order controls. |
| **Silo (self-sufficiency gauge)** | not started | Greenhouse harvest yields and Kitchen usage. | Depends on Greenhouse and Kitchen having data. Last. |
| **Handyman (error avatar)** | **stub** | `incidents` rows (deduped by fingerprint, database rule). | Table, grants and the out-of-band health timer with email exist. The mailbox path now exists (`tools/mailbox.py`), but the health timer stays independent of the database on purpose and does not use it. Missing: callers that write `incidents` on failure, and the red lantern in the UI. |
| **Notebook room type (platform)** | **operable** | `notebook_records` (JSONB plus a tsvector search column) and `notebook_audit` (no content), per collection from `config/notebooks/<collection>.json`. | Built: migration 004, the `codyhq_api` role (insert/update/soft-delete notebook records and mark mailbox messages read, nothing else; proven by `tests/api/roles_api.sh`), the API service in `api/`, and one generic room card driven by `GET /api/collections`. Adding a collection is one JSON file plus a building that mounts the card. The intake and ask agents (PLAN section 8) are not built: they would need a decision on scrubbing free-text notes first. |
| **Overworld `homestead_features`** | **stub** | `homestead_features` (table exists, read grant for the app role). | The map is hard-coded in `web/index.html`; making it data-driven is a separate UI task, not needed for any building above. |

## Recommended next two

1. **Handyman writes (`incidents`) and the importer's mailbox row.** The Farmhouse mailbox is real now (`docs/MAILBOX.md`), so the
   remaining pieces are small: callers that write `incidents` on failure, the red lantern in the UI, and one `notify()` call
   in the importer. Later buildings (Greenhouse frost alerts, Garage reminders, Debt Desk) report through the same CLI.
2. **Budget Office (targets).** The Budget pace card already exists and the group totals are already exported, so
   the remaining work is one `budgets` table, an owner CLI and a card tweak. It is the only finance room that is
   one migration away from doing real work, and it completes Phase 2's first item without touching the model or
   the API budget. Debt Desk is next after it (payoff scenarios are pure local computation).

Not recommended yet: the notebook room type. It unlocks six buildings at once, which is why it is the right step
after the two above, but it brings the first free-text user content into the system (so the scrub rules need a
decision first) and it is the first place an ask agent would call the model on non-financial data.
