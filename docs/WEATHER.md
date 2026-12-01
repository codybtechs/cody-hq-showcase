# Weather for the Deer blind

Current conditions and the next 12 hours, shown in the Deer blind. The readings come from the **nearest National Weather
Service station**, not from the blind itself, and the UI says so.

The HQ API makes no external calls (`docs/API.md`). A host-side collector does the fetching, the same handoff as the market
snapshot (`docs/MARKET.md`):

```
cron (root, every 30 min)  ->  tools/weather_snapshot.py  ->  https://api.weather.gov  (NWS, free, no key)
        |
        v  atomic write (temp file, chmod 0644, rename)
/opt/codyhq/data/weather/weather_snapshot.json        <- gitignored (data/), outside web/
        |  bind mount, read-only:  ./data/weather -> /srv/weather  (docker-compose.yml, codyhq-web)
        v
nginx: exact path /data/weather_snapshot.json -> /srv/weather/weather_snapshot.json   (GET/HEAD only, one file)
        v
web/blind.js  ->  window plate, right-hand panel, 12-hour strip, "Fill from current conditions"
```

Nothing in the browser talks to the weather service. The file is the whole interface.

## What leaves the box

One thing: the homestead **latitude and longitude**, rounded to 4 decimals, go to `api.weather.gov` in the `/points/{lat},{lon}`
request (and, from that response, the station id in the observations request). The User-Agent is the fixed string
`codyhq-weather (personal homestead dashboard)`: no email, no name, no contact. No key or account exists. The coordinates come
from `config/homestead.local.json` (gitignored). They are **never written** to the snapshot file, to the log, or to an error
message (errors name the step and the HTTP status, never a URL).

If `config/homestead.local.json` is missing or unreadable the collector falls back to the made-up placeholder in
`config/homestead.example.json`, prints a loud warning, and writes `"location_is_placeholder": true` so the UI can say the
numbers are not for your homestead.

## The file: `weather_snapshot.json`, schema 1

```json
{
  "schema": 1,
  "generated_at": "2030-11-03T15:20:00Z",
  "source": "National Weather Service (api.weather.gov), nearest station: not measured at the blind itself",
  "location_is_placeholder": false,
  "station_id": "KTST",
  "station_name": "Testville Municipal Airport",
  "observed_at": "2030-11-03T15:15:00Z",
  "temp_f": 39.2,
  "wind_mph": 11.2,
  "wind_gust_mph": 18.0,
  "wind_deg": 315,
  "wind_dir": "NW",
  "pressure_inhg": 29.92,
  "pressure_trend": "falling",
  "description": "Mostly Cloudy",
  "next_12h": [
    { "time": "2030-11-03T15:00:00Z", "temp_f": 41.0, "wind_mph": 5.0, "wind_dir": "NE", "short": "Mostly Cloudy" }
  ]
}
```

(The values above are synthetic; the real samples are in `tests/weather/samples/`.)

- All times are UTC with a trailing `Z`. `next_12h` has up to 12 entries, starting with the hour that contains "now".
- **Any value can be `null`** (the station did not report it, or it was out of a plausible range, or in a unit we will not
  guess). The UI shows a dash for that value only. If no station had a recent observation, `station_id`, `observed_at` and the
  current values are all `null` and only `next_12h` is filled.
- `wind_dir` is exactly one of the sit form's options: `N NE E SE S SW W NW`, `Calm` (under 1 mph) or `Variable` (wind with
  no usable direction). The forecast's 16-point names round to the 8 points (NNE becomes NE, ENE becomes E: 22.5 degrees rounds
  clockwise). A forecast range such as "5 to 10 mph" is stored as its top, 10.
- `pressure_inhg` is the newest reading's own pressure (sea-level if the station reports it, else station pressure).
  `pressure_trend` is `rising`, `falling` or `steady` against the reading about 3 hours earlier from the **same** pressure
  field, with a 0.03 inHg (about 1 hPa) threshold; `null` when there is no comparable earlier reading.
- Conversions: degrees C to F, km/h to mph (divide by 1.609344), Pa to inHg (divide by 3386.389). They are tested against known
  values in `tests/weather/test_weather.py`.

## What the collector calls (verified against the live service)

1. `GET /points/{lat},{lon}` -> `properties.forecastHourly`, `properties.observationStations`, `properties.timeZone`.
2. `GET {observationStations}` (it is `/gridpoints/{office}/{x},{y}/stations`) -> `features[].properties`: `stationIdentifier`,
   `name`, `distance.value` (metres). The list comes nearest first; the collector sorts by distance anyway and tries at most 3.
3. `GET /stations/{id}/observations?limit=50` -> `features[].properties`: `timestamp`, `textDescription`, `temperature`
   (`wmoUnit:degC`), `windSpeed` and `windGust` (`wmoUnit:km_h-1`), `windDirection` (degrees), `barometricPressure` and
   `seaLevelPressure` (`wmoUnit:Pa`). Each is `{ "unitCode", "value" }` and `value` can be `null`.
   **`limit=50`, not 12:** a station reporting every 5 minutes gives only an hour of history in 12 readings, and the 3-hour
   pressure trend needs about 3 hours.
4. `GET {forecastHourly}` -> `properties.periods[]`: `startTime`, `endTime` (with offsets), `temperature` + `temperatureUnit`
   (F), `windSpeed` (text, e.g. `"5 mph"`), `windDirection` (16-point text, `""` when calm), `shortForecast`.

A station is skipped for the next-nearest if its newest observation is older than 90 minutes. Redirects off
`api.weather.gov`, a response over 4 MB, and any `forecastHourly`/`observationStations` address outside `api.weather.gov` are
refused. Timeout 15 s, one retry (server errors, 429, network errors).

## Failure behaviour

Any failure leaves the previous file untouched, prints one short line to stderr (for example
`weather_snapshot: observations failed (HTTP 503) (previous snapshot kept)`) and exits 1. The file is only replaced by a
complete, valid snapshot. A snapshot with no usable observation **and** no forecast is a failure.

## Cron (VPS)

Run as root from the repo; the output directory must exist and be readable by the web container's user, and the collector
creates it if it is missing (do this once so the compose bind mount is not created by Docker as root):

```
mkdir -p /opt/codyhq/data/weather && chmod 755 /opt/codyhq/data/weather
python3 -I -B /opt/codyhq/tools/weather_snapshot.py && ls -l /opt/codyhq/data/weather/     # first run by hand: expect mode -rw-r--r--
```

`/etc/cron.d/codyhq-weather`:

```
*/30 * * * * root cd /opt/codyhq && /usr/bin/python3 -I -B tools/weather_snapshot.py >> /var/log/codyhq-weather.log 2>&1 || /usr/bin/python3 -I -B tools/mailbox.py post --source weather --severity warn --title "Weather snapshot failed" --link "#blind" >> /var/log/codyhq-weather.log 2>&1
```

The collector itself has no database dependency. When it fails (exit 1) the `||` runs the mailbox tool, which puts one warn row in
the Farmhouse inbox (`docs/MAILBOX.md`); the mailbox dedupe (one unread row per title per 24 hours) stops a repeat flood every 30
minutes. If the mailbox is down too, the `||` branch just fails and the log keeps both lines. A snapshot that stops being written
at all (cron stopped, host down) is caught by `tools/mailbox_watch.py`, which warns when the file is older than 3 hours.

The log holds one line per run (a timestamp-free success line or a short failure line) and never a coordinate. Add it to
logrotate if you want it capped. After adding the mount, recreate the web container once:
`docker compose up -d --force-recreate codyhq-web` (a new bind mount and the single-file `nginx.conf` mount need a recreate,
not a reload).

Check from any tailnet device: `curl -s http://<TAILSCALE_IP>:5680/data/weather_snapshot.json`. A missing file is a plain 404
and the blind says "no weather snapshot yet".

## The UI

- **Window plate** (in the blind's window, next to the sun and moon): temperature, wind arrow and speed.
- **Right-hand panel**: temperature, wind arrow + mph, gusts, pressure with its trend, the station name, and "observed N min
  ago". The reading is badged **STALE** when `observed_at` is over **3 hours** old (or, with no `observed_at`, when
  `generated_at` is). A missing, unreadable or wrong-schema file gives a clear message instead of numbers, and the rest of the
  blind keeps working. A one-line note says the values are from the nearest NWS station, not the blind itself.
- **Next 12 hours**: a compact strip, one cell per hour (local time at the homestead, temperature, wind arrow + mph).
- **Sit form**: a "Fill from current conditions" button sets wind direction, wind mph and temperature from the snapshot. They
  stay editable and nothing is saved until you press Save. If the snapshot is missing or stale the button says why instead of
  filling.

The UI is read-only: it only GETs the snapshot file. This room never states season dates or rules.

## Tests

- `python3 -I -B tests/weather/test_weather.py` (offline): unit conversions, mapping, nulls, trend, atomic write, failure
  behaviour, no coordinates in the output, nginx/compose/doc wiring.
- `python3 -I -B tools/weather_snapshot.py --selftest`: runs the whole parser over the saved synthetic samples in
  `tests/weather/samples/` and checks the result field by field. Run it after changing the parser.
- `tests/api/browser_blind.js`: the readout, strip, stale/missing states and the fill button in a real browser.
