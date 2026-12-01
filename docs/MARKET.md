# Market Stall

A read-only view of a separate paper-trading bot, drawn from one JSON file. Cody HQ never talks to the bot, never
holds a key for it and never sends anything to it.

Status: the HQ side is built (the stall is a building you walk into, see "The building"), and the field mapping now follows the bot's real response
shapes (see "What the page reads"). It is not operable until the host cron below exists and has written a first real
snapshot; run the keys-only check below on that file to confirm the names still match.

## The handoff

```
paper-trading bot (host service, 127.0.0.1 only)   <- Cody HQ never reaches this, never imports from it
        |  GET its own API
        v
host cron (written separately, runs as a host user, holds whatever the bot needs; HQ holds nothing)
        |  atomic write
        v
/opt/codyhq/data/market/market_snapshot.json       <- gitignored (data/), outside web/
        |  bind mount, read-only:  ./data/market -> /srv/market  (docker-compose.yml, codyhq-web)
        v
nginx: exact path /data/market_snapshot.json -> /srv/market/market_snapshot.json   (GET/HEAD only, one file)
        |  same published address as the rest of the site (Tailscale IP, port 5680)
        v
web/market.js builds the panels, web/stall.js draws the room  (browser: one GET when you enter the stall or press Refresh)
```

No key of any kind enters HQ: no bot token, no broker credential, no database role. The web container gets a
read-only view of one directory and nginx exposes one file out of it. A missing file is a plain 404 ("no market
snapshot yet"); other files the cron leaves in that directory are not reachable.

### What the host cron must do (contract)

1. Create the directory once, before `docker compose up`, so Docker does not create it as root:
   `install -d -m 0755 -o <cron user> /opt/codyhq/data/market`.
2. Every 5 minutes or so (the page calls a snapshot stale after 15 minutes, so three missed runs), fetch the nine
   endpoints and write the file as an atomic replace: write a temp file in the same directory, `fsync`, then
   `rename` it over `market_snapshot.json`. A reader must never see a half-written file. The file must be mode
   0644 (the container's nginx runs as uid 101 and must be able to read it).
3. Set `generated_at` to the UTC time the fetches started, ISO 8601 with `Z` (for example `2030-02-10T06:00:00Z`).
4. If one endpoint fails, still write the file and put `{"_error": "short reason"}` in that slot. Do not put
   stack traces, URLs with tokens or response bodies in the reason. If every endpoint fails, keep the previous
   file instead, so the stale badge tells the truth.
5. Write an allow-list, not the whole response. The page ignores fields it does not know, but the file is served
   as it is: anything in it (account ids, account numbers, emails, order ids tied to a real account) reaches every
   browser on the tailnet. Drop identifiers on the host. Keep the lists short (the page shows at most 25 open
   trades, 25 recent trades, 30 signals, 30 days and 30 holdings, so a few hundred rows is plenty). Keep the file
   well under 1 MB.
6. Never log the response bodies of the portfolio endpoint.

The portfolio slot is real brokerage data (positions and value). Treat the file as financial data under CLAUDE.md
rule 5: Tailscale only, gitignored, never copied into docs, tests or fixtures.

## Schema 1

```json
{
  "schema": 1,
  "generated_at": "2030-02-10T06:00:00Z",
  "endpoints": {
    "dashboard": {},
    "status": {},
    "paper_stats": {},
    "paper_daily": [],
    "paper_trades_open": [],
    "paper_trades": [],
    "paper_signals": [],
    "sentiment_latest": {},
    "broker_portfolio": {}
  }
}
```

`endpoints.*` are the bot's own API responses, passed through. The list endpoints are wrappers, not bare lists:
`paper_daily` is `{"days": [...]}`, `paper_trades` and `paper_trades_open` are `{"trades": [...]}`, `paper_signals` is
`{"signals": [...]}`; `broker_portfolio` is `{"account": {...}, "fetched_at": ..., "holdings": [...]}`. Bare lists
are still accepted. Rules the page follows:

- `schema` must be `1` and `endpoints` must be an object; anything else (including bad JSON) is "unreadable".
- Every endpoint is optional. Missing, `null` or `{"_error": "..."}` empties that room only, with the reason.
- Unknown fields are never drawn. Known fields are looked up under several candidate names, first present wins.
- A missing number is a dash, never a zero. Wrong types (a string where a list was expected, and so on) are treated as
  missing; nothing throws, and one room failing to draw cannot blank the others.
- Every string is placed as text. Nothing from the file is ever used as markup, a URL or a class name.

## Freshness

`generated_at` older than 15 minutes shows a **STALE** badge and a warning line; so does a missing or unreadable
`generated_at` ("age unknown"). The age is judged in the browser when the stall is drawn, against the browser's
clock, so a wrong device clock moves the badge; a `generated_at` in the browser's future counts as fresh. There is no
polling: the file is fetched when you enter the stall and when Refresh is pressed. All times on the page are UTC.

## What the page reads

The bot's real field names (given by Cody from the bot's API) are matched first. The older guesses are kept after
them as fallbacks, so a bare list or an earlier name still draws. The lookups are the string lists in
`web/market.js`; the table below is the contract.

| Room | Endpoint | Fields (real names first) |
|---|---|---|
| Header status line | `generated_at` | "N on shift · N overdue · N failing · N stale trades · snapshot fresh 1 min · paper · read-only", plus the snapshot time (UTC) and FRESH or STALE |
| Paper Desk, tiles | `paper_stats` | `total_pnl`, `total_trades`, `wins`+`losses` (win rate), `win_rate`, `latest_signal` (only as a last fallback for the Signal Board). Tiles: Total P&L, Win rate, **Closed** = `total_trades` minus the open count (the bot counts open trades in `total_trades`), **Avg P&L / trade** = `total_pnl / total_trades`, Open. A paper balance tile appears only if a `balance`-style field exists (the real shape has none). An `avg win` / `avg loss` line appears only if `avg_win` / `avg_loss` (or `average_*`) is a number in `paper_stats`; it is never derived |
| Open count | `paper_trades_open`, `dashboard.open_trades` | the length of the open trades list. `status.open_positions` is used only when no list arrived at all (it has been seen reading 0 beside nine open trades). An empty list is 0 |
| Today (right panel) and Strategy breakdown | `dashboard.today_performance`, `dashboard.strategy_today` | `total_pnl`, `trades_taken`, `win_rate`/`wins`/`losses`, `best_trade{symbol,pnl}`, `worst_trade{...}`; per strategy `name`, `wins`, `losses`, `pnl` |
| Paper Desk, daily P&L | `paper_daily.days[]` | `date`, `daily_pnl` (also `win_rate`). About 99 rows in any order: sorted by date here, the last 30 are drawn, bars above and below a zero line. A bare list or a `{date: pnl}` map also works |
| Paper Desk, open trades | `paper_trades_open.trades[]`, else `dashboard.open_trades[]` | `symbol`, `direction`, `shares`, `entry_price`, `entry_time`, `strategy_name`; value is `unrealized_pnl` if the bot sends one (rows with `result_usd: null` show no value) |
| Paper Desk, recent trades | `paper_trades.trades[]` | the same plus `exit_price`, `exit_time`, `exit_reason`, `result_usd` (the P&L), `result_pct`; newest first by `exit_time` |
| Signal board (detail view) | `paper_signals.signals[]`, else `dashboard.live_signals[]`, else `paper_stats.latest_signal` | `symbol`, `signal`, `timestamp`, `composite`, `strategy_name`, `market_bias`, `vix`, `is_choppy`. The note says when a fallback source was used |
| Sentiment | `sentiment_latest`, else `dashboard.sentiment` | `fg_value` + `fg_label` (Fear & Greed), `vix` + `vix_label`, `btc_momentum`, `spy_momentum`, `market_bias`, `timestamp`. Values are shown as the bot sends them, with no unit or scale assumed. An older `score`/`label` shape still draws |
| Crypto portfolio (top band) | `broker_portfolio`, else `dashboard.broker` | `account.portfolio_value` / `total_value`, `account.buying_power` / `buying_power`, `fetched_at`; per holding `asset`, `quantity` (or `available_qty`), `value` (or `value_usd`), `current_price` (or `price_usd`). Holdings are compact rows: asset, value, and % of the portfolio value shown above (of the listed holdings when the payload has no total), computed here; the bot's `pct` is not used. View only |
| Bot Health, Jobs & tickers and Last scan (detail view); Crew cards (left panel) | `status`, plus `dashboard.system` | `healthy`, `scheduler_running`, `kalshi_connected`, `news_connected`, `claude_connected`, `bot_running`, `open_positions`, `next_run`, `started_at`, `schedule_interval_hours`, `bot_version`; `last_scan{ran_at,markets_seen,opportunities,trades_taken,trigger,summary,error}`; `jobs[]` and `tickers[]` as below |

All P&L and money fields are dollars. Prices, quantities and momentum are plain numbers with no unit added.
Timestamps are ISO strings or epoch seconds or milliseconds, always drawn in UTC.

### The building

The stall is entered like the Finance barn, not opened as a report: tap the stall on the map, the camera eases to it, the iris closes and reopens inside, and the breadcrumb reads "homestead / market stall". The barn and the stall share one scene system (a small building table in `web/index.html`: door hit rect, camera target, interior, entry mat, breadcrumb, hint, what runs before and after a visit). There is no Market button and no modal. Esc, or the door mat, walks back out; with reduced motion both ways are a crossfade; the animations pause when the tab is hidden.

The interior (`web/stall.js`) is a procedural isometric room in the barn's style, built from shapes and text nodes only. Each prop is a focusable button (`tabindex`, `role="button"`, an `aria-label` that carries its readout) and shows one piece of the snapshot; pressing it opens that detail below the scene:

| Prop | Shows | Opens |
|---|---|---|
| Chalkboard | portfolio value and buying power (blurred by Hide $) | Portfolio |
| Crates on the counter | the top three holdings, sized by share of the portfolio, each tagged with its value | Portfolio |
| Trader's desk and ledger book | total paper P&L | Paper Desk: tiles, chart, open and recent trades, strategies |
| Signal lantern post | latest signal (lantern colour: buy green, sell red, none amber) | Signal Board |
| Barometer | fear & greed needle, VIX | Sentiment |
| Bell | red and swinging when the bot reports a problem or a job is overdue, stale or failing | Bot Health: jobs & tickers, last scan |
| Dusty crates, back corner | one per STALE OPEN trade (up to six), count and oldest age on the sign | Open paper trades |
| Door mat | leaves the stall | |

Five characters stand at the stations, each with a status lamp from the job's own flags (green OK, amber overdue or stale, red failing and blinking, grey paused or no data): `paper_trader` Trader, `rh_monitor` Weigher, `sentiment` Weatherman, `signal_tracker` Signalman, `kalshi_scan` Scout. They are matched on the job's id only; a job that is not one of the five still gets a card, as plain "Crew". Pressing a character opens Bot Health.

Beside the scene: the LEFT panel is Crew (one card per job: name, role, status chip OK / OVERDUE / STALE / PAUSED / FAILING / UNKNOWN, last success, runs, interval). The RIGHT panels are Portfolio (value, buying power, holdings, % of portfolio), the Stocks placeholder ("not connected yet"), Today, and Notifications (stale open trades, each overdue, stale or failing job, a stale snapshot, or "All quiet"; each card opens the view that shows it). The default detail below the scene is the Paper Desk tiles and the 30-day chart, nothing expanded; a selected detail shows its sections expanded, with "Back to overview" to return. A job's STALE state is the bot's own `stale` flag when its `overdue` flag is not set; STALE counts with overdue.

With no usable snapshot the room still stands: the chalkboard says "no snapshot yet" (or "snapshot unreadable", "could not load"), every prop is still there, readouts are empty and the lamps are off, and the detail panel gives the longer message. Night and Hide $ (the toolbar) cover the room and every panel; Refresh sits in the header.

### Layout

The page uses the whole screen while you are inside the stall: no width cap, a 24px gutter (12px on phones), and the root font size follows the viewport (`clamp(14px, 0.85vw + 6px, 18px)`, only while the stall is open) with the stall's sizes in rem. From 1100px: crew left, scene centre, status right (340px each from about 1545px, 22vw below that), the detail panel under the scene in the centre column, the side panels sticky. From 700px: the scene on top, status and crew side by side under it, then the detail. On a phone: header line, scene, status cards, crew, then the detail. Everything the page shows is collapsible content inside the detail views; there is no 4th column.

### Strategy names and stale opens

Every trade and signal row carries a strategy chip. Rows only have `strategy_id`, so it is looked up in `dashboard.strategy_today` (`strategy_id` -> `name`); with no match the chip reads "strategy N", and a row's own `strategy_name` is used when it has no id. `strategy_id` is the one id-like field the page reads, and only as a whole number from 0 to 9999; anything else is ignored. Two rows for the same symbol and signal are two strategies taking it.

An open paper trade whose `entry_time` is more than 24 hours before `generated_at` (the browser clock if that is unreadable) gets a **STALE OPEN · N d** badge, is listed first, and is counted in the section summary, the Open tile and the strip. An unreadable entry time is never flagged.

### Win rate scale

The scale of `win_rate` is not known. If every `win_rate` value in the snapshot (stats, today, daily rows) is 1 or
less, they are read as fractions (0.55 is 55%); if any is above 1, they are all read as percents (55 is 55%, and a
stray 0.5 beside it is 0.5%). Where wins and losses are both present they are used instead, because that ratio is
exact. No value at all shows a dash.

### Ids and account numbers

No id or account field is ever read: `id`, `account_id`, `account_number`, `signal_id` and the like are
in no lookup list (`strategy_id` is the one exception, see above) (the one use of `id` is as the name of a job in `status.jobs`). On top of that, any run of 8 or
more digits in text that is drawn is replaced by `#`, so an account-number-like value that arrives as a symbol or a
map key still cannot show. Tests plant synthetic account numbers and ids at every level and check the DOM text,
attributes and class names. Nothing is logged by the page. The file itself still carries whatever the cron wrote, so
the allow-list in the cron contract above still applies.

### Bot Health rules

Per job (`status.jobs[]`: `id`, `interval_seconds`, `healthy`, `overdue`, `stale`, `paused`, `runs`, `failures`,
`consecutive_failures`, `missed_runs`, `last_run_at`, `last_success_at`, `last_error`, `last_error_at`,
`next_run_time`):

- **PAUSED** when `paused` is true (never shown as overdue or failing).
- **FAILING** when `healthy` is false (or an older status word says so).
- **OVERDUE** when the bot's own `overdue` or `stale` flag is true. If either flag is present (true or false) the bot
  decides and nothing is derived. Only when a job carries neither flag is overdue derived: more than 2 intervals
  between `last_success_at` and `generated_at`. A job with no flag and no interval is never marked overdue.
- **OK** when `healthy` is true, or (derived case) it has a last success inside that window; otherwise **UNKNOWN**.
- The row also shows runs and failures, failures in a row, missed runs, next run and the last error with its time.

Per ticker (`status.tickers[]`): **FAILING** when `consecutive_failures` is above 0, **STALE** when the bot's `stale`
is true, otherwise **OK**, with `last_outcome`, last polled, scored and success times and the last error.

Overdue is judged at snapshot time, so a stale snapshot does not turn every job red on its own; the room says the
snapshot is stale instead. The Bot Health view's summary and the header line count failing jobs, overdue and stale jobs, and the bell follows them (and the bot's own
verdict).

## Check a real snapshot (no values printed)

After the cron has run once, compare the bot's field names with the table above. This prints keys only:

```
jq '.endpoints | map_values(if type == "array" then (.[0] // {} | keys?) elif type == "object" then keys else type end)' \
   /opt/codyhq/data/market/market_snapshot.json
```

Then, from any tailnet device: `curl -s -o /dev/null -w '%{http_code}\n' http://<TAILSCALE_IP>:5680/data/market_snapshot.json`
(404 until the first file exists, 200 after) and open the Market Stall from the toolbar or the stall on the map.

## Tests and fixtures

`python3 -I -B tests/market/test_market.py` runs `tests/market/market_render_test.js` (fake DOM; needs node) plus
checks on the compose mount, the nginx location, `.gitignore`, the page wiring and these docs. All data in the tests
is synthetic and generated in memory (invented tickers, round numbers, 2030 dates). Do not commit anything from
`/opt/codyhq/data`, and do not paste a real snapshot into a test, a fixture or a doc; `.gitignore` covers `data/`
and must keep doing so.

## Not in scope

No order entry, no buttons that act on the bot, no writes back to the host, no auth to the bot, no live polling,
no model call on this data. If any of those is ever wanted it needs a new decision, not a tweak to this page.
