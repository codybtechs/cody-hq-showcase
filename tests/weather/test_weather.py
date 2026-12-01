#!/usr/bin/env python3
"""tools/weather_snapshot.py: conversions, mapping, null handling, trend, atomic write, failure behaviour, no coordinates in the
output, and the nginx / compose / doc wiring. Synthetic samples only (tests/weather/samples), no network.
Run:  python3 -I -B tests/weather/test_weather.py"""
import copy
import datetime
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SAMPLES = os.path.join(HERE, "samples")
spec = importlib.util.spec_from_file_location("weather_snapshot", os.path.join(ROOT, "tools", "weather_snapshot.py"))
W = importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)


def sample(name):
    with open(os.path.join(SAMPLES, name), encoding="utf-8") as fh:
        return json.load(fh)


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as fh:
        return fh.read()


NOW = W.parse_time("2030-11-03T15:20:00Z")


def fetcher(obs=None, hourly=None, stations=None, extra=None):
    docs = {"points": sample("points.json"), "stations": stations or sample("stations.json"),
            "hourly": hourly or sample("hourly.json"), "KTST": obs or sample("observations_KTST.json")}
    docs.update(extra or {})
    calls = []

    def fetch(url, what):
        calls.append(url)
        if "/points/" in url:
            return docs["points"]
        if url.endswith("/stations"):
            return docs["stations"]
        if url.endswith("/hourly"):
            return docs["hourly"]
        m = re.search(r"/stations/([A-Z0-9]+)/observations", url)
        if m and m.group(1) in docs:
            d = docs[m.group(1)]
            if isinstance(d, Exception):
                raise d
            return d
        raise W.Failure("no such sample")
    fetch.calls = calls
    return fetch


def q(unit, v):
    return {"unitCode": unit, "value": v}


class Units(unittest.TestCase):
    def test_celsius_to_fahrenheit(self):
        for c, f in ((0, 32.0), (37, 98.6), (-40, -40.0), (4.0, 39.2), (19, 66.2), (-17.7778, 0.0)):
            self.assertEqual(W.temp_f(q("wmoUnit:degC", c)), f, c)

    def test_kmh_to_mph(self):
        for k, m in ((0, 0.0), (1.609344, 1.0), (16.09344, 10.0), (5.544, 3.4), (18.0, 11.2), (100, 62.1)):
            self.assertEqual(W.speed_mph(q("wmoUnit:km_h-1", k)), m, k)
        self.assertEqual(W.speed_mph(q("wmoUnit:m_s-1", 10)), 22.4)

    def test_pascal_to_inhg(self):
        for pa, i in ((101325, 29.92), (102776.9, 30.35), (100000, 29.53), (98000, 28.94)):
            self.assertEqual(W.pressure_inhg(q("wmoUnit:Pa", pa)), i, pa)

    def test_unknown_units_and_junk_are_null_not_guessed(self):
        self.assertIsNone(W.temp_f(q("wmoUnit:K", 280)))
        self.assertIsNone(W.speed_mph(q("wmoUnit:knot", 10)))
        self.assertIsNone(W.pressure_inhg(q("wmoUnit:hPa", 1013)))
        for bad in (None, {}, {"value": None, "unitCode": "wmoUnit:degC"}, {"value": "5", "unitCode": "wmoUnit:degC"},
                    {"value": float("nan"), "unitCode": "wmoUnit:degC"}, {"value": True, "unitCode": "wmoUnit:degC"}, "x"):
            self.assertIsNone(W.temp_f(bad), bad)
        self.assertIsNone(W.temp_f(q("wmoUnit:degC", 500)), "implausible readings are dropped")
        self.assertIsNone(W.pressure_inhg(q("wmoUnit:Pa", 5000)))
        self.assertIsNone(W.speed_mph(q("wmoUnit:km_h-1", -3)))


class WindWords(unittest.TestCase):
    def test_degrees_to_the_forms_eight_points(self):
        cases = {0: "N", 10: "N", 22: "N", 22.5: "NE", 45: "NE", 67: "NE", 67.5: "E", 90: "E", 135: "SE", 180: "S", 225: "SW", 270: "W",
                 315: "NW", 337: "NW", 337.5: "N", 359: "N", 360: "N"}
        for deg, want in cases.items():
            self.assertEqual(W.deg_to_dir8(deg), want, deg)
        self.assertIsNone(W.deg_to_dir8(None))
        self.assertIsNone(W.deg_to_dir8(400))
        self.assertIsNone(W.deg_to_dir8(-5))

    def test_every_output_is_a_form_option(self):
        fields = {f["name"]: f for f in json.loads(read("config", "notebooks", "sits.json"))["fields"]}
        opts = set(fields["wind_dir"]["options"])
        got = {W.wind_dir(s, d) for s in (None, 0.0, 0.5, 3.0, 20.0) for d in (None, 0, 45, 100, 200, 359)}
        got |= {W.forecast_dir(t, s) for t in ("", "N", "NNE", "SSW", "VAR", "x") for s in (None, 0.0, 5.0)}
        self.assertTrue(got - {None} <= opts, got - opts)

    def test_calm_and_variable(self):
        self.assertEqual(W.wind_dir(0.0, 80), "Calm")
        self.assertEqual(W.wind_dir(0.9, 80), "Calm")
        self.assertEqual(W.wind_dir(5.0, None), "Variable")
        self.assertIsNone(W.wind_dir(None, None))
        self.assertEqual(W.wind_dir(None, 90), "E")
        self.assertEqual(W.forecast_dir("", 0.0), "Calm")
        self.assertEqual(W.forecast_dir("", 5.0), "Variable")
        self.assertEqual(W.forecast_dir("VAR", 5.0), "Variable")
        self.assertEqual(W.forecast_dir("ENE", 6.0), "E")

    def test_forecast_speed_text(self):
        for t, v in (("5 mph", 5.0), ("5 to 10 mph", 10.0), ("0 mph", 0.0), ("12 mph", 12.0), ("Calm", None), ("", None), (None, None), ("10 knots", None)):
            self.assertEqual(W.forecast_speed(t), v, t)


class Pipeline(unittest.TestCase):
    def test_samples_give_the_expected_snapshot(self):
        snap, warns = W.build(44.0, -85.0, fetcher(), NOW, tz="America/Detroit")
        exp = {k: v for k, v in sample("expected.json").items() if not k.startswith("_")}
        self.assertEqual(snap, exp)
        self.assertEqual(warns, [])

    def test_no_coordinates_anywhere_in_the_output(self):
        snap, _ = W.build(44.1234, -85.4321, fetcher(), NOW)
        text = json.dumps(snap)
        for needle in ("41.89", "84.03", '"lat"', '"lon"', "geometry", "coordinates", "http://", "https://"):
            self.assertNotIn(needle, text)

    def test_requests_go_to_nws_only_with_rounded_coordinates_and_the_nearest_station(self):
        f = fetcher()
        W.build(44.12341234, -85.43211234, f, NOW)
        self.assertTrue(all(u.startswith("https://api.weather.gov/") for u in f.calls), f.calls)
        self.assertEqual(f.calls[0], "https://api.weather.gov/points/44.1234,-85.4321")
        obs = [u for u in f.calls if "/observations" in u]
        self.assertEqual(obs, ["https://api.weather.gov/stations/KTST/observations?limit=50"], "KTST is nearer than KTS2; 'bad id' is skipped")

    def test_pressure_trend_rising_falling_steady_and_unknown(self):
        o = sample("observations_KTST.json")
        self.assertEqual(W.current_from(o["features"])["pressure_trend"], "falling")
        rising = copy.deepcopy(o)
        for f in rising["features"]:
            f["properties"]["barometricPressure"]["value"] = 101325 + 578 - (f["properties"]["barometricPressure"]["value"] - 101325)
        self.assertEqual(W.current_from(rising["features"])["pressure_trend"], "rising")
        steady = copy.deepcopy(o)
        for f in steady["features"]:
            f["properties"]["barometricPressure"]["value"] = 101325.0
        self.assertEqual(W.current_from(steady["features"])["pressure_trend"], "steady")
        short = copy.deepcopy(o)
        short["features"] = short["features"][:12]                      # one hour of 5-minute readings: no 3-hour comparison possible
        self.assertIsNone(W.current_from(short["features"])["pressure_trend"])

    def test_trend_threshold_is_0_03_inhg_in_one_hundredth_steps(self):
        o = copy.deepcopy(sample("observations_KTST.json"))
        for f in o["features"]:
            f["properties"]["barometricPressure"]["value"] = 101325.0
        o["features"][36]["properties"]["barometricPressure"]["value"] = 101325.0 + 0.02 * W.PA_PER_INHG
        self.assertEqual(W.current_from(o["features"])["pressure_trend"], "steady")
        o["features"][36]["properties"]["barometricPressure"]["value"] = 101325.0 + 0.03 * W.PA_PER_INHG
        self.assertEqual(W.current_from(o["features"])["pressure_trend"], "falling")
        o["features"][36]["properties"]["barometricPressure"]["value"] = 101325.0 - 0.03 * W.PA_PER_INHG
        self.assertEqual(W.current_from(o["features"])["pressure_trend"], "rising")

    def test_trend_never_mixes_sea_level_with_station_pressure(self):
        o = copy.deepcopy(sample("observations_KTST.json"))
        o["features"][0]["properties"]["seaLevelPressure"] = q("wmoUnit:Pa", 101500)
        cur = W.current_from(o["features"])
        self.assertEqual(cur["pressure_inhg"], 29.97)
        self.assertIsNone(cur["pressure_trend"], "newest uses sea-level, the earlier reading only has station pressure: say nothing")

    def test_null_fields_are_null_one_by_one(self):
        o = copy.deepcopy(sample("observations_KTST.json"))
        p = o["features"][0]["properties"]
        for k in ("temperature", "windSpeed", "windGust", "windDirection", "barometricPressure", "seaLevelPressure"):
            p[k] = {"unitCode": p[k]["unitCode"], "value": None}
        p["textDescription"] = None
        cur = W.current_from(o["features"])
        self.assertEqual({k: v for k, v in cur.items() if k != "observed_at"}, {k: None for k in cur if k != "observed_at"})
        self.assertEqual(cur["observed_at"], "2030-11-03T15:15:00Z")
        o2 = copy.deepcopy(sample("observations_KTST.json"))
        o2["features"][0]["properties"]["windGust"]["value"] = None
        c2 = W.current_from(o2["features"])
        self.assertIsNone(c2["wind_gust_mph"])
        self.assertEqual(c2["temp_f"], 39.2)

    def test_newest_reading_is_found_whatever_the_order(self):
        o = sample("observations_KTST.json")
        self.assertEqual(W.current_from(list(reversed(o["features"])))["observed_at"], "2030-11-03T15:15:00Z")

    def test_forecast_starts_with_the_current_hour_and_has_twelve_entries(self):
        snap, _ = W.build(44.0, -85.0, fetcher(), NOW)
        f = snap["next_12h"]
        self.assertEqual(len(f), 12)
        self.assertEqual(f[0]["time"], "2030-11-03T15:00:00Z")
        self.assertEqual([x["wind_dir"] for x in f][:4], ["NE", "E", "Calm", "SE"])
        self.assertEqual(f[6]["wind_mph"], 15.0, "'9 to 15 mph' keeps the top of the range")

    def test_a_shorter_forecast_is_kept_and_celsius_periods_convert(self):
        h = copy.deepcopy(sample("hourly.json"))
        h["properties"]["periods"] = h["properties"]["periods"][:4]
        h["properties"]["periods"][1]["temperature"], h["properties"]["periods"][1]["temperatureUnit"] = 10, "C"
        snap, _ = W.build(44.0, -85.0, fetcher(hourly=h), NOW)
        self.assertEqual(len(snap["next_12h"]), 3)
        self.assertEqual(snap["next_12h"][0]["temp_f"], 50.0)

    def test_missing_observation_still_gives_a_forecast_but_nothing_at_all_fails(self):
        both_down = {"KTST": W.Failure("x"), "KTS2": W.Failure("x")}
        snap, _ = W.build(44.0, -85.0, fetcher(extra=both_down), NOW)
        self.assertIsNone(snap["station_id"])
        self.assertIsNone(snap["temp_f"])
        self.assertEqual(len(snap["next_12h"]), 12)
        h = copy.deepcopy(sample("hourly.json"))
        h["properties"]["periods"] = []
        with self.assertRaises(W.Failure):
            W.build(44.0, -85.0, fetcher(hourly=h, extra=both_down), NOW)

    def test_a_stale_nearest_station_falls_through_to_the_next_fresh_one(self):
        stale = copy.deepcopy(sample("observations_KTST.json"))
        for f in stale["features"]:
            f["properties"]["timestamp"] = (W.parse_time(f["properties"]["timestamp"]) - datetime.timedelta(hours=5)).isoformat()
        fresh = copy.deepcopy(sample("observations_KTST.json"))
        snap, warns = W.build(44.0, -85.0, fetcher(obs=stale, extra={"KTS2": fresh}), NOW)
        self.assertEqual(snap["station_id"], "KTS2")
        self.assertEqual(snap["station_name"], "Second Test Field")
        self.assertEqual(warns, [])
        only_stale, warns2 = W.build(44.0, -85.0, fetcher(obs=stale, extra={"KTS2": W.Failure("x")}), NOW)
        self.assertEqual(only_stale["station_id"], "KTST")
        self.assertEqual(only_stale["observed_at"], "2030-11-03T10:15:00Z")
        self.assertTrue(any("last 90 minutes" in w for w in warns2))

    def test_an_address_off_api_weather_gov_is_refused(self):
        pts = copy.deepcopy(sample("points.json"))
        pts["properties"]["forecastHourly"] = "https://evil.example/hourly"
        with self.assertRaises(W.Failure):
            W.build(44.0, -85.0, fetcher(extra={"points": pts}), NOW)

    def test_free_text_is_cleaned_and_capped(self):
        o = copy.deepcopy(sample("observations_KTST.json"))
        o["features"][0]["properties"]["textDescription"] = "Cloudy\n\x07" + "x" * 200
        d = W.current_from(o["features"])["description"]
        self.assertLessEqual(len(d), 60)
        self.assertNotIn("\n", d)

    def test_timezone_mismatch_warns(self):
        _, warns = W.build(44.0, -85.0, fetcher(), NOW, tz="America/Chicago")
        self.assertTrue(any("timeZone" in w for w in warns))


class Fetching(unittest.TestCase):
    def _run(self, outcomes):
        seen = []

        class Resp:
            def __init__(self, b):
                self.b = b

            def read(self, n=-1):
                return self.b

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class Opener:
            def open(self, req, timeout=None):
                seen.append((req.full_url, dict(req.header_items()), timeout))
                o = outcomes[min(len(seen), len(outcomes)) - 1]
                if isinstance(o, Exception):
                    raise o
                return Resp(o)
        orig = W.urllib.request.build_opener
        W.urllib.request.build_opener = lambda *a, **k: Opener()
        sleeps = []
        try:
            f = W.make_fetch(sleep=sleeps.append)
            try:
                return f("https://api.weather.gov/points/1.0000,2.0000", "points lookup"), seen, sleeps, None
            except W.Failure as e:
                return None, seen, sleeps, str(e)
        finally:
            W.urllib.request.build_opener = orig

    def test_user_agent_has_no_contact_and_a_timeout_is_set(self):
        _, seen, _, _ = self._run([b"{}"])
        self.assertEqual(seen[0][1]["User-agent"], "codyhq-weather (personal homestead dashboard)")
        self.assertNotIn("@", seen[0][1]["User-agent"])
        self.assertEqual(seen[0][2], 15)
        self.assertEqual(W.USER_AGENT, "codyhq-weather (personal homestead dashboard)")

    def test_one_retry_on_server_errors_then_success(self):
        got, seen, sleeps, err = self._run([urllib.error.HTTPError("u", 503, "x", {}, None), b'{"a": 1}'])
        self.assertEqual((got, len(seen), len(sleeps), err), ({"a": 1}, 2, 1, None))

    def test_only_one_retry_and_the_message_has_no_url(self):
        _, seen, _, err = self._run([urllib.error.URLError("https://api.weather.gov/points/1.0000,2.0000 boom")])
        self.assertEqual(len(seen), 2)
        self.assertEqual(err, "points lookup failed (network error)")
        self.assertNotIn("1.0000", err)
        _, seen2, _, err2 = self._run([urllib.error.HTTPError("u", 500, "x", {}, None)])
        self.assertEqual((len(seen2), err2), (2, "points lookup failed (HTTP 500)"))

    def test_a_404_is_not_retried_and_junk_is_a_failure(self):
        _, seen, _, err = self._run([urllib.error.HTTPError("u", 404, "x", {}, None)])
        self.assertEqual((len(seen), err), (1, "points lookup failed (HTTP 404)"))
        _, _, _, err2 = self._run([b"<html>not json</html>"])
        self.assertIn("not JSON", err2)


class Files(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wxtest.")
        self.out = os.path.join(self.d, "w", "weather_snapshot.json")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_atomic_write_creates_the_dir_leaves_no_temp_and_is_0644(self):
        W.write_atomic(self.out, {"schema": 1, "x": 1})
        W.write_atomic(self.out, {"schema": 1, "x": 2})
        with open(self.out) as fh:
            self.assertEqual(json.load(fh), {"schema": 1, "x": 2})
        self.assertEqual(os.listdir(os.path.dirname(self.out)), ["weather_snapshot.json"])
        if os.name == "posix":
            self.assertEqual(os.stat(self.out).st_mode & 0o777, 0o644)

    def test_a_failed_write_keeps_the_old_file_and_cleans_up(self):
        W.write_atomic(self.out, {"old": True})
        orig = W.os.replace

        def boom(a, b):
            raise OSError("disk")
        W.os.replace = boom
        try:
            with self.assertRaises(W.Failure):
                W.write_atomic(self.out, {"new": True})
        finally:
            W.os.replace = orig
        with open(self.out) as fh:
            self.assertEqual(json.load(fh), {"old": True})
        self.assertEqual(os.listdir(os.path.dirname(self.out)), ["weather_snapshot.json"])

    def test_location_reads_the_local_file_and_the_placeholder_is_loud(self):
        cfg = os.path.join(self.d, "h.json")
        with open(cfg, "w") as fh:
            json.dump({"lat": 45.5, "lon": -86.5, "timeZone": "America/Detroit"}, fh)
        self.assertEqual(W.load_location(cfg), (45.5, -86.5, "America/Detroit", False, []))
        lat, lon, tz, ph, warns = W.load_location(os.path.join(self.d, "missing.json"))
        self.assertTrue(ph)
        self.assertTrue(warns and "LOUD WARNING" in warns[0] and "PLACEHOLDER" in warns[0])
        for bad in ('{"lat": 99, "lon": 0}', '{"lat": "x", "lon": 0}', "{nope", "[]"):
            with open(cfg, "w") as fh:
                fh.write(bad)
            self.assertTrue(W.load_location(cfg)[3], bad)

    def test_selftest_passes_as_a_subprocess(self):
        p = subprocess.run([sys.executable, "-I", "-B", os.path.join(ROOT, "tools", "weather_snapshot.py"), "--selftest"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("selftest ok", p.stdout)

    def _main(self, fake):
        cfg = os.path.join(self.d, "h.json")
        with open(cfg, "w") as fh:
            json.dump({"lat": 44.1234, "lon": -85.4321, "timeZone": "America/Detroit"}, fh)
        orig = W.make_fetch
        W.make_fetch = lambda *a, **k: fake
        err, out = [], []
        oe, oo = sys.stderr, sys.stdout
        sys.stderr = type("E", (), {"write": lambda s, t: err.append(t), "flush": lambda s: None})()
        sys.stdout = type("O", (), {"write": lambda s, t: out.append(t), "flush": lambda s: None})()
        try:
            code = W.main(["--config", cfg, "--out", self.out])
        finally:
            W.make_fetch = orig
            sys.stderr, sys.stdout = oe, oo
        return code, "".join(out), "".join(err)

    def test_main_writes_on_success_and_prints_no_location(self):
        # the sample "now" is in 2030, so the real clock sees a stale station and warns; the file is still written
        code, out, err = self._main(fetcher())
        self.assertEqual(code, 0, err)
        with open(self.out) as fh:
            body = fh.read()
        self.assertNotIn("41.89", out + err + body)
        self.assertNotIn("84.03", out + err + body)

    def test_main_failure_keeps_the_previous_file_exits_nonzero_with_a_short_message(self):
        W.write_atomic(self.out, {"previous": True})

        def fake(url, what):
            raise W.Failure("%s failed (HTTP 503)" % what)
        code, out, err = self._main(fake)
        self.assertEqual(code, 1)
        with open(self.out) as fh:
            self.assertEqual(json.load(fh), {"previous": True})
        self.assertIn("previous snapshot kept", err)
        self.assertLess(len(err), 200)
        self.assertNotIn("41.89", err)

        def weird(url, what):
            raise RuntimeError("https://api.weather.gov/points/44.1234,-85.4321")
        code, out, err = self._main(weird)
        self.assertEqual(code, 1)
        self.assertNotIn("41.89", err)
        with open(self.out) as fh:
            self.assertEqual(json.load(fh), {"previous": True})


class Wiring(unittest.TestCase):
    def test_the_script_is_stdlib_only_with_no_shell(self):
        src = read("tools", "weather_snapshot.py")
        mods = set(re.findall(r"^(?:import|from) ([a-z_.]+)", src, flags=re.M))
        self.assertLessEqual(mods, {"argparse", "datetime", "json", "math", "os", "re", "sys", "tempfile", "time", "urllib.error", "urllib.request"})
        code = re.sub(r'""".*?"""', "", src, flags=re.S)
        for bad in ("subprocess", "os.system", "shell=True", "eval(", "exec(", "requests", "mailto"):
            self.assertNotIn(bad, code, bad)
        self.assertEqual(re.findall(r'USER_AGENT = "([^"]*)"', src), ["codyhq-weather (personal homestead dashboard)"])
        self.assertEqual(re.findall(r'^BASE = "([^"]*)"', src, flags=re.M), ["https://api.weather.gov"])

    def test_compose_mounts_the_weather_dir_read_only(self):
        compose = read("docker-compose.yml")
        self.assertIn("- ./data/weather:/srv/weather:ro", compose)
        self.assertEqual(len(re.findall(r"/srv/weather", compose)), 1)

    def test_nginx_has_one_exact_get_only_location_for_the_snapshot(self):
        n = read("nginx", "nginx.conf")
        locs = re.findall(r"location = /data/weather_snapshot\.json \{(.*?)\n        \}", n, flags=re.S)
        self.assertEqual(len(locs), 1)
        self.assertIn("alias /srv/weather/weather_snapshot.json;", locs[0])
        self.assertIn("$request_method !~ ^(GET|HEAD)$", locs[0])
        self.assertNotIn("autoindex", n)
        self.assertEqual(len(re.findall(r"/srv/weather", n)), 1)

    def test_data_dir_is_gitignored(self):
        self.assertIn("\ndata/\n", "\n" + read(".gitignore"))

    def test_samples_are_synthetic_and_hold_no_real_place_or_contact(self):
        for name in os.listdir(SAMPLES):
            t = read("tests", "weather", "samples", name)
            self.assertNotRegex(t, r"\S+@\S+\.\S+|Springfield|Shelbyville", name)
            self.assertNotRegex(t, r'"(latitude|longitude|lat|lon)"', name)

    def test_weather_doc_states_the_contract(self):
        d = read("docs", "WEATHER.md")
        for needle in ("/opt/codyhq/data/weather/weather_snapshot.json", "*/30 * * * *", "/var/log/codyhq-weather.log", "api.weather.gov",
                       "never written", "wind_dir", "pressure_trend", "next_12h", "limit=50", "--selftest", "STALE", "3 hours"):
            self.assertIn(needle, d, needle)


if __name__ == "__main__":
    unittest.main(verbosity=1)
