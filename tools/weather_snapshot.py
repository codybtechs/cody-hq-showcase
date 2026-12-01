#!/usr/bin/env python3
"""Weather snapshot for the Deer blind:  python3 -I -B tools/weather_snapshot.py [--out PATH] [--config PATH] [--selftest]

Host-side collector (cron, see docs/WEATHER.md). The HQ API makes no external calls; this script is the only thing that
talks to the weather service, and the web container only ever reads the file it writes.

  config/homestead.local.json (lat, lon, timeZone)            <- gitignored; the placeholder is used only with a loud warning
    -> https://api.weather.gov/points/{lat},{lon}             -> forecastHourly, observationStations
    -> the stations list (nearest first)                      -> /stations/{id}/observations
    -> hourly forecast                                        -> next 12 hours
    -> ONE scrubbed JSON file, written atomically (temp file in the same directory, chmod 0644, os.replace).

What leaves the box: the coordinates (rounded to 4 decimals) go to api.weather.gov in the /points request, and the station
id goes in the observations request. Nothing else, no account, no key. The coordinates are NEVER written to the output file
or printed: error messages name the step and the HTTP status, never a URL.

Failure rules: any failure keeps the previous file untouched, prints one short line to stderr and exits 1. A missing field
inside a good response is stored as null for that field only.

Python standard library only (urllib). No email or contact in the User-Agent.
"""
import argparse
import datetime
import json
import math
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(ROOT, "data", "weather", "weather_snapshot.json")        # /opt/codyhq/data/weather/ on the VPS
DEFAULT_CONFIG = os.path.join(ROOT, "config", "homestead.local.json")
EXAMPLE_CONFIG = os.path.join(ROOT, "config", "homestead.example.json")
SAMPLES = os.path.join(ROOT, "tests", "weather", "samples")

BASE = "https://api.weather.gov"
USER_AGENT = "codyhq-weather (personal homestead dashboard)"
SCHEMA = 1
TIMEOUT = 15
RETRY_WAIT = 2.0
OBS_LIMIT = 50                  # 5-minute stations: 12 observations would only span an hour, a 3-hour trend needs ~37
MAX_STATIONS = 3                # nearest first; the next is tried only if the nearer one has nothing recent
FRESH_MIN = 90                  # an observation older than this makes us try the next station
TREND_HOURS = 3
TREND_WINDOW_MIN = 45           # the earlier reading may be this far from exactly 3 hours back
TREND_STEADY_INHG = 0.03        # about 1 hPa over 3 hours: the usual rising/falling threshold
FORECAST_HOURS = 12

DIRS8 = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
COMPASS16 = {"N": 0.0, "NNE": 22.5, "NE": 45.0, "ENE": 67.5, "E": 90.0, "ESE": 112.5, "SE": 135.0, "SSE": 157.5, "S": 180.0,
             "SSW": 202.5, "SW": 225.0, "WSW": 247.5, "W": 270.0, "WNW": 292.5, "NW": 315.0, "NNW": 337.5}
KMH_PER_MPH = 1.609344
PA_PER_INHG = 3386.389


class Failure(Exception):
    """A short, location-free message that is safe to print and log."""


# ------------------------------------------------------------------ units and mapping

def num(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        return None
    return float(x)


def quantity(q):
    """{'value': .., 'unitCode': ..} -> (value, unit code) or (None, None)."""
    if not isinstance(q, dict):
        return None, None
    v = num(q.get("value"))
    u = q.get("unitCode")
    return (v, u) if v is not None and isinstance(u, str) else (None, None)


def c_to_f(c):
    return c * 9.0 / 5.0 + 32.0


def kmh_to_mph(k):
    return k / KMH_PER_MPH


def pa_to_inhg(pa):
    return pa / PA_PER_INHG


def in_range(v, lo, hi):
    return v if v is not None and lo <= v <= hi else None


def temp_f(q):
    v, u = quantity(q)
    if v is None:
        return None
    if u in ("wmoUnit:degC", "unit:degC"):
        v = c_to_f(v)
    elif u not in ("wmoUnit:degF", "unit:degF"):
        return None                                       # an unknown unit is never guessed at
    return in_range(round(v, 1), -80.0, 140.0)


def speed_mph(q):
    v, u = quantity(q)
    if v is None:
        return None
    if u in ("wmoUnit:km_h-1", "unit:km_h-1"):
        v = kmh_to_mph(v)
    elif u in ("wmoUnit:m_s-1", "unit:m_s-1"):
        v = kmh_to_mph(v * 3.6)
    else:
        return None
    return in_range(round(v, 1), 0.0, 250.0)


def pressure_inhg(q):
    v, u = quantity(q)
    if v is None or u not in ("wmoUnit:Pa", "unit:Pa"):
        return None
    return in_range(round(pa_to_inhg(v), 2), 25.0, 33.0)


def deg_to_dir8(deg):
    """Compass degrees -> the sit form's 8-point option. 22.5 degrees rounds clockwise (NNE -> NE, ENE -> E)."""
    d = num(deg)
    if d is None or not 0.0 <= d <= 360.0:
        return None
    return DIRS8[int(math.floor((d % 360.0 + 22.5) / 45.0)) % 8]


def wind_dir(speed, deg):
    """The form's options: N..NW, Calm, Variable. No wind -> Calm; wind with no usable direction -> Variable."""
    if speed is not None and speed < 1.0:
        return "Calm"
    d = deg_to_dir8(deg)
    if d is not None:
        return d
    return "Variable" if speed is not None else None


def forecast_dir(text, speed):
    t = (text or "").strip().upper()
    if t in COMPASS16:
        return deg_to_dir8(COMPASS16[t]) if (speed is None or speed >= 1.0) else "Calm"
    if speed is not None and speed < 1.0:
        return "Calm"
    if t in ("VAR", "VRB", "VARIABLE"):
        return "Variable"
    return "Variable" if speed is not None else None


def forecast_speed(text):
    """'5 mph' -> 5.0; '5 to 10 mph' -> 10.0 (the top of the range, the cautious reading); anything else -> None."""
    nums = re.findall(r"\d+(?:\.\d+)?", text or "")
    if not nums or "mph" not in (text or ""):
        return None
    return in_range(max(float(n) for n in nums), 0.0, 250.0)


def parse_time(s):
    """ISO 8601 with an offset -> aware UTC datetime, else None."""
    if not isinstance(s, str):
        return None
    try:
        t = datetime.datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone(datetime.timezone.utc) if t.tzinfo else None


def iso_z(t):
    return t.astimezone(datetime.timezone.utc).replace(microsecond=0, tzinfo=None).isoformat() + "Z"


def short_text(s, n=60):
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", s if isinstance(s, str) else "").strip()
    return s[:n] if s else None


# ------------------------------------------------------------------ the pipeline (pure; the fetcher is injected)

def pressure_series(feats):
    """[(time, inHg, field)] newest first, each observation using sea-level pressure if it has it, else station pressure."""
    out = []
    for f in feats:
        p = f.get("properties") if isinstance(f, dict) else None
        if not isinstance(p, dict):
            continue
        t = parse_time(p.get("timestamp"))
        if t is None:
            continue
        for field in ("seaLevelPressure", "barometricPressure"):
            v = pressure_inhg(p.get(field))
            if v is not None:
                out.append((t, v, field))
                break
    out.sort(key=lambda r: r[0], reverse=True)
    return out


def pressure_trend(series):
    """rising / falling / steady from the newest reading against the one about 3 hours before it (same pressure field), else None."""
    if not series:
        return None
    t0, p0, field = series[0]
    want = t0 - datetime.timedelta(hours=TREND_HOURS)
    best = None
    for t, p, fld in series[1:]:
        gap = abs((t - want).total_seconds()) / 60.0
        if fld == field and gap <= TREND_WINDOW_MIN and (best is None or gap < best[0]):
            best = (gap, p)
    if best is None:
        return None
    diff = round(p0 - best[1], 2)                              # readings are 0.01 inHg steps: compare without float dust
    return "rising" if diff >= TREND_STEADY_INHG else "falling" if diff <= -TREND_STEADY_INHG else "steady"


def current_from(feats):
    feats = [f for f in feats if isinstance(f, dict) and isinstance(f.get("properties"), dict) and parse_time(f["properties"].get("timestamp"))]
    if not feats:
        return None
    feats.sort(key=lambda f: parse_time(f["properties"]["timestamp"]), reverse=True)
    p = feats[0]["properties"]
    series = pressure_series(feats)
    spd = speed_mph(p.get("windSpeed"))
    deg, _ = quantity(p.get("windDirection"))
    pressure = None
    if series and series[0][0] == parse_time(p["timestamp"]):         # only the newest reading's own pressure counts as "current"
        pressure = series[0][1]
    return {
        "observed_at": iso_z(parse_time(p["timestamp"])),
        "temp_f": temp_f(p.get("temperature")),
        "wind_mph": spd,
        "wind_gust_mph": speed_mph(p.get("windGust")),
        "wind_deg": int(round(deg)) % 360 if deg is not None and 0 <= deg <= 360 else None,
        "wind_dir": wind_dir(spd, deg),
        "pressure_inhg": pressure,
        "pressure_trend": pressure_trend(series) if pressure is not None else None,
        "description": short_text(p.get("textDescription")),
    }


def forecast_from(periods, now):
    out = []
    for p in periods if isinstance(periods, list) else []:
        if not isinstance(p, dict):
            continue
        start, end = parse_time(p.get("startTime")), parse_time(p.get("endTime"))
        if start is None or end is None or end <= now:
            continue
        t = num(p.get("temperature"))
        unit = p.get("temperatureUnit")
        if t is not None:
            t = c_to_f(t) if unit == "C" else t if unit == "F" else None
        spd = forecast_speed(p.get("windSpeed"))
        out.append({"time": iso_z(start), "temp_f": in_range(round(t, 1), -80.0, 140.0) if t is not None else None, "wind_mph": spd,
                    "wind_dir": forecast_dir(p.get("windDirection"), spd), "short": short_text(p.get("shortForecast"))})
    out.sort(key=lambda r: r["time"])
    return out[:FORECAST_HOURS]


def api_url(u, what):
    if not isinstance(u, str) or not u.startswith(BASE + "/"):
        raise Failure("unexpected %s address in the points response" % what)
    return u


def station_ids(stations):
    feats = stations.get("features") if isinstance(stations, dict) else None
    rows = []
    for i, f in enumerate(feats if isinstance(feats, list) else []):
        p = f.get("properties") if isinstance(f, dict) else None
        sid = p.get("stationIdentifier") if isinstance(p, dict) else None
        if not isinstance(sid, str) or not re.fullmatch(r"[A-Z0-9]{3,6}", sid):
            continue
        dist, _ = quantity(p.get("distance"))
        rows.append((dist if dist is not None else 1e12, i, sid, short_text(p.get("name"), 80)))
    rows.sort()
    return [(r[2], r[3]) for r in rows[:MAX_STATIONS]]


def build(lat, lon, fetch, now, placeholder=False, tz=None):
    """Fetch and assemble the snapshot dict. `fetch(url, what)` returns parsed JSON or raises Failure."""
    pts = fetch("%s/points/%.4f,%.4f" % (BASE, lat, lon), "points lookup")
    props = pts.get("properties") if isinstance(pts, dict) else None
    if not isinstance(props, dict):
        raise Failure("points lookup: unreadable response")
    hourly_url = api_url(props.get("forecastHourly"), "forecast")
    stations_url = api_url(props.get("observationStations"), "stations")
    warnings = []
    if tz and isinstance(props.get("timeZone"), str) and props["timeZone"] != tz:
        warnings.append("configured timeZone differs from the one NWS reports for this point")

    station, current, stale_fallback = None, None, None
    for sid, name in station_ids(fetch(stations_url, "stations list")):
        try:
            obs = fetch("%s/stations/%s/observations?limit=%d" % (BASE, sid, OBS_LIMIT), "observations")
        except Failure:
            continue
        cur = current_from(obs.get("features") if isinstance(obs, dict) and isinstance(obs.get("features"), list) else [])
        if cur is None or cur["temp_f"] is None and cur["wind_mph"] is None:
            continue
        age_min = (now - parse_time(cur["observed_at"])).total_seconds() / 60.0
        if age_min <= FRESH_MIN:
            station, current = (sid, name), cur
            break
        if stale_fallback is None:
            stale_fallback = ((sid, name), cur)                            # kept in case no nearby station is fresh
    if current is None and stale_fallback is not None:
        station, current = stale_fallback
        warnings.append("no nearby station had an observation in the last %d minutes" % FRESH_MIN)

    hourly = fetch(hourly_url, "hourly forecast")
    periods = hourly.get("properties", {}).get("periods") if isinstance(hourly, dict) and isinstance(hourly.get("properties"), dict) else None
    forecast = forecast_from(periods, now)

    if current is None and not forecast:
        raise Failure("no usable observation or forecast in the responses")
    snap = {
        "schema": SCHEMA,
        "generated_at": iso_z(now),
        "source": "National Weather Service (api.weather.gov), nearest station: not measured at the blind itself",
        "location_is_placeholder": bool(placeholder),
        "station_id": station[0] if station else None,
        "station_name": station[1] if station else None,
    }
    blank = {"observed_at": None, "temp_f": None, "wind_mph": None, "wind_gust_mph": None, "wind_deg": None, "wind_dir": None,
             "pressure_inhg": None, "pressure_trend": None, "description": None}
    snap.update(current or blank)
    snap["next_12h"] = forecast
    return snap, warnings


# ------------------------------------------------------------------ network

class _SameHost(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith(BASE + "/"):
            raise urllib.error.URLError("redirect off api.weather.gov refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def make_fetch(timeout=TIMEOUT, retry_wait=RETRY_WAIT, sleep=time.sleep):
    opener = urllib.request.build_opener(_SameHost())

    def fetch(url, what):
        last = "no response"
        for attempt in (0, 1):                                              # one retry
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/geo+json"})
                with opener.open(req, timeout=timeout) as r:
                    body = r.read(4 * 1024 * 1024 + 1)
                if len(body) > 4 * 1024 * 1024:
                    raise Failure("%s: response too large" % what)
                try:
                    return json.loads(body.decode("utf-8"))
                except ValueError:
                    raise Failure("%s: response was not JSON" % what)
            except urllib.error.HTTPError as e:
                last = "HTTP %d" % e.code
                if e.code < 500 and e.code != 429:
                    break
            except Failure:
                raise
            except Exception:                                               # timeouts, DNS, TLS: the text may hold the URL, drop it
                last = "network error"
            if attempt == 0:
                sleep(retry_wait)
        raise Failure("%s failed (%s)" % (what, last))
    return fetch


# ------------------------------------------------------------------ files

def load_location(config_path):
    """(lat, lon, timeZone, is_placeholder, warnings). The placeholder is a made-up place and only a fallback."""
    tried = [(config_path, False), (EXAMPLE_CONFIG, True)] if os.path.abspath(config_path) != os.path.abspath(EXAMPLE_CONFIG) else [(config_path, True)]
    for path, placeholder in tried:
        try:
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            continue
        lat, lon = num(raw.get("lat")) if isinstance(raw, dict) else None, num(raw.get("lon")) if isinstance(raw, dict) else None
        if lat is None or lon is None or not -90.0 <= lat <= 90.0 or not -180.0 <= lon <= 180.0:
            continue
        tz = raw.get("timeZone") if isinstance(raw.get("timeZone"), str) else None
        warns = []
        if placeholder:
            warns.append("LOUD WARNING: config/homestead.local.json is missing or unreadable, so the PLACEHOLDER location is being used. "
                         "These readings are NOT for your homestead. Copy config/homestead.example.json to config/homestead.local.json and set your coordinates.")
        return lat, lon, tz, placeholder, warns
    raise Failure("no readable location: create config/homestead.local.json (lat, lon, timeZone)")


def write_atomic(path, snap):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".weather_snapshot.", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(snap, fh, indent=2, ensure_ascii=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)                                               # the web container reads it as another user
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise Failure("could not write the snapshot file")


# ------------------------------------------------------------------ selftest and main

def selftest():
    """Runs the whole pipeline over the saved synthetic samples; no network. Exit code 0 only if every check passes."""
    def load(name):
        with open(os.path.join(SAMPLES, name), encoding="utf-8") as fh:
            return json.load(fh)
    pts, stations, hourly, expected = load("points.json"), load("stations.json"), load("hourly.json"), load("expected.json")
    now = parse_time(expected["_now"])

    def fetch(url, what):
        if "/points/" in url:
            return pts
        if url.endswith("/stations"):
            return stations
        if "/observations" in url:
            sid = re.search(r"/stations/([A-Z0-9]+)/", url).group(1)
            return load("observations_%s.json" % sid)
        if url.endswith("/hourly"):
            return hourly
        raise Failure("unexpected url in selftest")
    snap, _ = build(44.0, -85.0, fetch, now, tz="America/Detroit")
    problems = []
    for k, want in expected.items():
        if k.startswith("_"):
            continue
        if snap.get(k) != want:
            problems.append("%s: got %r, want %r" % (k, snap.get(k), want))
    text = json.dumps(snap)
    if re.search(r'"(lat|lon|lng|latitude|longitude|geometry|coordinates)"', text) or "-85.0" in text:
        problems.append("the snapshot holds a coordinate or a lat/lon key")
    out = os.path.join(tempfile.mkdtemp(prefix="wxself."), "weather_snapshot.json")
    try:
        write_atomic(out, snap)
        with open(out, encoding="utf-8") as fh:
            if json.load(fh) != snap:
                problems.append("written file differs from the snapshot")
        left = [n for n in os.listdir(os.path.dirname(out)) if n != "weather_snapshot.json"]
        if left:
            problems.append("temp files left behind: %s" % left)
        if os.name == "posix" and (os.stat(out).st_mode & 0o777) != 0o644:
            problems.append("file mode is not 0644")
    finally:
        try:
            os.unlink(out)
            os.rmdir(os.path.dirname(out))
        except OSError:
            pass
    for p in problems:
        print("selftest FAIL: " + p, file=sys.stderr)
    if not problems:
        print("selftest ok: %d fields checked against the saved samples" % (len(expected) - 1))
    return 1 if problems else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Write the Deer blind weather snapshot (NWS, nearest station).")
    ap.add_argument("--out", default=os.environ.get("CODYHQ_WEATHER_OUT") or DEFAULT_OUT, help="snapshot path (env CODYHQ_WEATHER_OUT)")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="homestead config with lat, lon, timeZone")
    ap.add_argument("--selftest", action="store_true", help="check the parser against the saved synthetic samples (no network)")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    try:
        lat, lon, tz, placeholder, warns = load_location(args.config)
        for w in warns:
            print("weather_snapshot: " + w, file=sys.stderr)
        snap, more = build(lat, lon, make_fetch(), datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0), placeholder, tz)
        for w in more:
            print("weather_snapshot: warning: " + w, file=sys.stderr)
        write_atomic(args.out, snap)
    except Failure as e:
        print("weather_snapshot: " + str(e) + " (previous snapshot kept)", file=sys.stderr)
        return 1
    except Exception as e:                                                  # never print e: it can hold a URL, and so a coordinate
        print("weather_snapshot: unexpected %s (previous snapshot kept)" % type(e).__name__, file=sys.stderr)
        return 1
    print("weather_snapshot: wrote %s, station %s, %d forecast hours" % (snap["generated_at"], snap["station_id"] or "none", len(snap["next_12h"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
