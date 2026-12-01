# Farmhouse mailbox

The mailbox is the one place the farm tells Cody something happened. Tools put a short, scrubbed row in; the inbox on the map
reads them and Cody marks them read. It has no model agent and no new infrastructure: the `mailbox` table and its grants have
existed since migration 002, and there is **no migration, no new table and no new container** in this feature.

```
tools/categorize.py, classify.py, export_snapshot.py, mailbox_watch.py, weather cron
        |  tools/mailbox.py   (scrub -> validate -> one INSERT as codyhq_app, via docker exec psql)
        v
   Postgres: mailbox
        ^  SELECT, and UPDATE read_at only
        |  codyhq-api   GET /api/mailbox?limit=50, POST /api/mailbox/<id>/read      (docs/API.md; the write exception is unchanged)
        |
   nginx /api/  <-  web/inbox.js  (the Mailbox button and panel on the map)
```

The earlier plan (`docs/BUILDINGS.md`) had an exporter write `web/data/mailbox.json`. That is dropped: the API already serves the
list and the read mark, and a file could not carry the read mark back.

## Sources

`source` is a short lowercase word. These are the ones that exist today:

| Source | Posted by | Rows |
|---|---|---|
| `categorizer` | `tools/categorize.py` (real runs, not `--dry-run`) | info "N transactions categorized, M need review" when there was something to categorize; warn "Categorizer failed" / "Categorizer refused to run" |
| `classifier` | `tools/classify.py` (real runs) | info "Classifier finished: N suggestions need review"; warn "Classifier stopped early" (body: the fixed stop reason, e.g. `budget_not_set`); warn "Classifier failed" / "refused to run" |
| `export` | `tools/export_snapshot.py` (command line) | warn "Ledger snapshot export failed" |
| `weather` | the weather cron line (`docs/WEATHER.md`), through the mailbox CLI | warn "Weather snapshot failed", link `#blind` |
| `watch` | `tools/mailbox_watch.py` (cron: weather hourly, ledger weekly) | warn "Ledger snapshot is out of date" (older than 6 days, checked weekly), warn "Weather snapshot is out of date" (older than 3 h) |
| `farmhouse` | `python3 -I -B tools/mailbox.py --test-message` | info "Mailbox is live" |
| `bills` | `tools/bills_mail.py` (real runs, not `--dry-run`; `docs/BILLS.md`) | info "New bills and payments from email" (counts only); warn "Bills mail: skipped email that failed sender checks"; warn "Bills mail import failed" / "refused to run". Link `#ledgerSection` |

Not wired yet: the importer, and the Handyman `incidents` callers (the red lantern). They can post through the same CLI or library
later. A producer is one call to `tools/mailbox.py`; add its row to this table when you add it.

## Severities

`info`, `warn`, `crit` (the table's CHECK constraint). The inbox draws them as a small badge. Nothing in this change posts `crit`
yet; it is there for the Handyman work.

## Scrubbing (before anything is inserted)

`tools/mailbox.py` cleans `title` and `body` before they leave the process. The producers also send counts only (never a merchant
name or an amount), so this is a second net, not the first.

- control characters, bidi and zero-width characters, and backslashes are removed (a body keeps its line breaks);
- email addresses, URLs, digit runs of 4 or more, digit groups of 7 or more with separators (phone, account, card), and masked
  tokens like `xxxx1234` become `[email]`, `[url]` or `[number]`;
- anything that looks like a person name (two or more Capitalized Words, an honorific plus name, or two or more ALL-CAPS words)
  becomes `[name]`; HQ's own words (building names, CSV, API, ...) are exempt. This is a heuristic and over-scrubs on purpose;
- title is capped at 120 characters and body at 1000; a title that is empty after scrubbing is refused;
- `link` must start with `#` or `/` (not `//` or `/\`) and contain only URL-safe characters: no external URLs. The UI re-checks it.

## Dedupe and cap

Both are in the one INSERT statement. Neither needs an index or a migration, and both are best effort (two producers racing in the
same instant can slip a duplicate through).

- **Dedupe:** if an UNREAD row with the same `source` and the same (scrubbed) `title` exists from the last 24 hours, the insert is
  skipped. Reading the message re-opens the door for that title.
- **Cap:** at most 20 inserts per `source` in any rolling 24 hours; the 21st is skipped.

A skip is not an error: the CLI prints `mailbox: duplicate` or `mailbox: capped` and exits 0.

## What is NOT in the mailbox

- **The out-of-band health timer (`health/`, `ops/`).** It is deliberately independent of the database, so it must not depend on
  the mailbox. It keeps emailing through the existing alerts path.
- Money data. No amount, balance, account number, merchant name or statement text. Counts and fixed sentences only.
- Anything from the business HQ (never a building on this map), n8n, or any outside service.
- Secrets or environment values. The password is read inside the Postgres container and never reaches the tool, its argv or its
  output; psql's stderr is captured and dropped.
- A mailbox failure never fails the tool that reported it: callers use `notify()`, which cannot raise, and the CLI returns non-zero
  only for its own failure (1 database, 2 refused input).

## The inbox

Open it with the **Mailbox** button or the mailbox on the map. The button shows the number of UNREAD messages (hidden at zero; "50+"
if all fifty fetched are unread). The page fetches `GET /api/mailbox?limit=50` on load, when the panel opens, when the tab comes
back to the front, and every 60 seconds while it is visible. Each message shows its severity, title, body, "N min ago" and source;
clicking it (or its link) marks it read through `POST /api/mailbox/<id>/read`. Empty: "Nothing here. The farm is quiet." API down,
database down or rate limited (429): a plain message, never sample rows. All text is drawn with `textContent`.

## Commands

```
python3 -I -B tools/mailbox.py --test-message          # posts one info row "Mailbox is live" from source "farmhouse"
python3 -I -B tools/mailbox.py post --source X --severity warn --title "..." [--body "..."] [--link "#blind"]
python3 -I -B tools/mailbox_watch.py [--dry-run]       # both checks; the crons below run one each with --only weather|ledger
```

Run them on the VPS from `/opt/codyhq` as a user that can `docker exec` into `codyhq-postgres`.

### Cron: stale snapshots

`/etc/cron.d/codyhq-mailbox-watch`:

```
17 * * * * root cd /opt/codyhq && /usr/bin/python3 -I -B tools/mailbox_watch.py --only weather >> /var/log/codyhq-mailbox-watch.log 2>&1
17 9 * * 1 root cd /opt/codyhq && /usr/bin/python3 -I -B tools/mailbox_watch.py --only ledger >> /var/log/codyhq-mailbox-watch.log 2>&1
```

The weather check runs hourly (limit 3 hours). The ledger check runs once a week, Monday 09:17, with a limit of 6 days: the ledger
only changes when you import bank files, so a weekly look is enough, and a snapshot older than 6 days at that moment is a real
reminder. Because the check runs weekly and the dedupe holds one unread row per title per 24 hours, you get at most one ledger
reminder a week. `--only ledger|weather` runs one check; with no flag both run.

It reads two file modification times and nothing else: `web/data/ledger.json` (6 days, checked weekly) and
`data/weather/weather_snapshot.json`, or `$CODYHQ_WEATHER_OUT` (3 hours, checked hourly). A missing file counts as stale. Dedupe keeps the hourly weather run from piling up: one unread
row per title per day.

## Check it end to end (first run on the VPS)

The tests here use a stand-in for psql, so the first real insert happens on the VPS:

1. `python3 -I -B tools/mailbox.py --test-message` prints `mailbox: inserted`.
2. Reload the map: the Mailbox button shows 1; open it and see "Mailbox is live".
3. Click the message: the count goes to 0 and the row dims. Run step 1 again right away: with the first row now read, it inserts
   again; run it twice without reading and the second prints `mailbox: duplicate`.
4. Optional: `python3 -I -B tools/mailbox_watch.py --dry-run` prints `ledger ok|STALE` and `weather ok|STALE`.

## Tests

`tests/mailbox/`: `test_mailbox.py` (scrubbing, severity and link validation, dedupe and cap rules, the SQL touches only `mailbox` with
INSERT and SELECT, CLI), `test_watch.py`, `test_inbox.py` with `inbox_test.js` and `browser_mailbox.js` (a fake API; unread count,
mark read, empty, API down, 429, hostile text and links, polling), and the producer tests in `tests/m2/test_categorize.py`,
`tests/m2/test_classify.py` and `tests/m1/test_snapshot.py`. The browser test needs `PLAYWRIGHT_CORE` and a Chromium-family
browser, else it skips with the reason.
