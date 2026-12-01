#!/usr/bin/env python3
"""Collection schema loading and strict payload validation. No Postgres. Synthetic data only.
Run:  python3 -I -B -m unittest discover -s tests/api
"""
import json
import os
import tempfile
import unittest

from _h import collections, sit
from hq_api.schema import Collection, SchemaError, ValidationError, load_collections


def col(fields, **extra):
    raw = {"collection": "t", "fields": fields}
    raw.update(extra)
    return Collection(raw, "t.json")


def errs(c, payload):
    try:
        c.validate(payload)
    except ValidationError as e:
        return {(x["field"], x["code"]) for x in e.errors}
    return set()


class Sits(unittest.TestCase):
    def setUp(self):
        self.c = collections()["sits"]

    def test_a_good_sit_is_accepted_and_cleaned(self):
        d = self.c.validate(sit())
        self.assertEqual(d["stand"], "Ridge stand")
        self.assertEqual(d["sightings"], [{"species": "doe", "count": 2, "notes": "moving along the creek"}])
        self.assertIs(d["shot_taken"], False)

    def test_required_fields_and_empties(self):
        self.assertEqual(errs(self.c, {}), {("date", "required"), ("stand", "required")})
        self.assertEqual(errs(self.c, sit(date="", stand=None)), {("date", "required"), ("stand", "required")})
        d = self.c.validate(sit(wind_dir="", notes=None, sightings=[], temp_f=None))
        self.assertTrue(not any(k in d for k in ("wind_dir", "notes", "sightings", "temp_f")), "empty optional values are dropped")

    def test_unknown_fields_are_rejected_everywhere(self):
        self.assertIn(("secret", "unknown_field"), errs(self.c, sit(secret="x")))
        self.assertIn(("sightings[0].weight", "unknown_field"), errs(self.c, sit(sightings=[{"species": "doe", "weight": 3}])))

    def test_types_are_strict(self):
        bad = {"date": 20301103, "wind_mph": "8", "shot_taken": "no", "stand": 3, "notes": ["a"], "temp_f": True}
        got = errs(self.c, sit(**bad))
        for f, code in (("date", "not_a_string"), ("wind_mph", "not_a_number"), ("shot_taken", "not_a_bool"), ("stand", "not_a_string"),
                        ("notes", "not_a_string"), ("temp_f", "not_a_number")):
            self.assertIn((f, code), got, f)

    def test_dates(self):
        for ok in ("2030-02-28", "2028-02-29", "1999-12-31"):
            self.assertEqual(self.c.validate(sit(date=ok))["date"], ok)
        for bad in ("2030-02-30", "2029-02-29", "2030-13-01", "2030-1-1", "30-01-01", "2030/01/01", "2030-01-01T00:00", "1800-01-01", " ", "x"):
            self.assertIn(("date", "not_a_date"), errs(self.c, sit(date=bad)) | ({("date", "not_a_date")} if bad.strip() == "" else set()), bad)

    def test_time_format_is_a_hint_only_the_server_pattern_stays_strict(self):
        pub = {f["name"]: f for f in self.c.public()["fields"]}
        self.assertEqual(pub["start_time"]["format"], "time24")
        self.assertEqual(pub["end_time"]["format"], "time24")
        self.assertIn(("end_time", "bad_format"), errs(self.c, sit(end_time="6:00")))
        self.assertEqual(self.c.validate(sit(end_time="06:00"))["end_time"], "06:00")
        for bad in ({"format": "time12"}, {"format": "time24", "type": "number"}):
            f = dict({"name": "t", "type": "text", "label": "T"}, **bad)
            with self.assertRaises(SchemaError):
                col([f])
        with self.assertRaises(SchemaError):
            col([{"name": "t", "type": "multiline", "label": "T", "format": "time24"}])

    def test_select_options_and_pattern_and_numbers(self):
        self.assertIn(("stand", "not_an_option"), errs(self.c, sit(stand="Moon base")))
        self.assertIn(("wind_dir", "not_an_option"), errs(self.c, sit(wind_dir="north")))
        for t in ("5:45", "24:00", "06:60", "0610", "06:10pm", "06:10\n"):
            self.assertTrue([e for e in errs(self.c, sit(start_time=t)) if e[0] == "start_time"], "accepted %r" % t)
        self.assertEqual(self.c.validate(sit(start_time="23:59"))["start_time"], "23:59")
        self.assertIn(("wind_mph", "too_large"), errs(self.c, sit(wind_mph=101)))
        self.assertIn(("wind_mph", "too_small"), errs(self.c, sit(wind_mph=-1)))
        self.assertIn(("temp_f", "too_small"), errs(self.c, sit(temp_f=-61)))
        for junk in (float("nan"), float("inf")):
            self.assertIn(("wind_mph", "not_a_number"), errs(self.c, sit(wind_mph=junk)))
        self.assertIn(("sightings[0].count", "not_an_integer"), errs(self.c, sit(sightings=[{"species": "doe", "count": 1.5}])))

    def test_lengths(self):
        self.assertIn(("notes", "too_long"), errs(self.c, sit(notes="x" * 4001)))
        self.assertEqual(len(self.c.validate(sit(notes="x" * 4000))["notes"]), 4000)
        self.assertIn(("sightings[0].species", "too_long"), errs(self.c, sit(sightings=[{"species": "y" * 61}])))
        self.assertIn(("sightings", "too_many"), errs(self.c, sit(sightings=[{"species": "doe"}] * 21)))

    def test_control_characters(self):
        self.assertIn(("notes", "bad_characters"), errs(self.c, sit(notes="a\x00b")), "NUL cannot be stored in jsonb")
        self.assertIn(("stand", "bad_characters"), errs(self.c, sit(stand="Ridge\x07stand")))
        self.assertEqual(self.c.validate(sit(notes="line1\r\nline2\ttab"))["notes"], "line1\nline2\ttab")
        self.assertIn(("sightings[0].species", "bad_characters"), errs(self.c, sit(sightings=[{"species": "do\ne"}])))

    def test_whole_record_is_capped_at_16kb(self):
        big = sit(notes="n" * 4000, harvest_notes="h" * 4000, sightings=[{"species": "s" * 60, "notes": "z" * 200} for _ in range(20)])
        self.assertEqual(errs(self.c, big), set(), "just under the cap is fine")
        # 3 multiline fields would exceed it; use a collection that allows more text than the cap
        c = col([{"name": "a", "type": "multiline", "max_length": 8000}, {"name": "b", "type": "multiline", "max_length": 8000},
                 {"name": "c", "type": "multiline", "max_length": 8000}])
        self.assertEqual(errs(c, {"a": "x" * 8000, "b": "y" * 8000, "c": "z" * 8000}), {("_", "too_large")})

    def test_errors_never_echo_values(self):
        marker = "TOPSECRETVALUE"
        for payload in (sit(stand=marker), sit(date=marker), sit(wind_mph=marker), sit(**{marker: 1}), sit(notes=[marker])):
            try:
                self.c.validate(payload)
                self.fail("accepted")
            except ValidationError as e:
                self.assertNotIn(marker, json.dumps(e.errors), "an error repeated a value the client sent")

    def test_non_objects(self):
        for p in (None, [], "x", 3):
            self.assertEqual(errs(self.c, p), {("_", "not_an_object")})

    def test_search_text_is_only_the_searchable_fields(self):
        d = self.c.validate(sit(notes="frost", harvest_notes="none", wind_dir="NW"))
        s = self.c.search_text(d)
        for word in ("Ridge stand", "frost", "none", "doe", "creek"):
            self.assertIn(word, s)
        for word in ("NW", "2030", "06:10"):
            self.assertNotIn(word, s, "not a searchable field")

    def test_public_schema_for_the_form(self):
        p = self.c.public()
        self.assertEqual(p["collection"], "sits")
        self.assertEqual([f["name"] for f in p["fields"]][:3], ["date", "start_time", "end_time"])
        stand = [f for f in p["fields"] if f["name"] == "stand"][0]
        self.assertEqual(stand["type"], "select")
        self.assertIn("Home blind", stand["options"])
        lst = [f for f in p["fields"] if f["name"] == "sightings"][0]
        self.assertEqual([i["name"] for i in lst["item_fields"]], ["species", "count", "notes"])
        json.dumps(p)


class ConfigFiles(unittest.TestCase):
    def test_bad_definitions_are_refused_at_load(self):
        bad = [
            {"collection": "Bad", "fields": [{"name": "a", "type": "text"}]},
            {"collection": "t", "fields": []},
            {"collection": "t", "fields": [{"name": "a", "type": "money"}]},
            {"collection": "t", "fields": [{"name": "a", "type": "text"}, {"name": "a", "type": "text"}]},
            {"collection": "t", "fields": [{"name": "a", "type": "select"}]},
            {"collection": "t", "fields": [{"name": "a", "type": "select", "options": ["x", "x"]}]},
            {"collection": "t", "fields": [{"name": "a", "type": "text", "options": ["x"]}]},
            {"collection": "t", "fields": [{"name": "a", "type": "text", "max_length": 99999}]},
            {"collection": "t", "fields": [{"name": "a", "type": "number", "min": 5, "max": 1}]},
            {"collection": "t", "fields": [{"name": "a", "type": "bool", "searchable": True}]},
            {"collection": "t", "fields": [{"name": "a", "type": "text", "pattern": "("}]},
            {"collection": "t", "fields": [{"name": "a", "type": "text", "wat": 1}]},
            {"collection": "t", "fields": [{"name": "a", "type": "list", "item_fields": [{"name": "b", "type": "list", "item_fields": [{"name": "c", "type": "text"}]}]}]},
            {"collection": "t", "sort": "nope", "fields": [{"name": "a", "type": "text"}]},
            {"collection": "t", "extra": 1, "fields": [{"name": "a", "type": "text"}]},
        ]
        for raw in bad:
            with self.assertRaises(SchemaError, msg=json.dumps(raw)):
                Collection(raw, "t.json")

    def test_loader_checks_file_names_and_json(self):
        with tempfile.TemporaryDirectory() as d:
            def put(name, text):
                with open(os.path.join(d, name), "w", encoding="utf-8") as fh:
                    fh.write(text)
            put("t.json", json.dumps({"collection": "t", "fields": [{"name": "a", "type": "text"}]}))
            self.assertEqual(list(load_collections(d)), ["t"])
            put("other.json", json.dumps({"collection": "t", "fields": [{"name": "a", "type": "text"}]}))
            with self.assertRaises(SchemaError):
                load_collections(d)
            os.remove(os.path.join(d, "other.json"))
            put("broken.json", "{not json")
            with self.assertRaises(SchemaError):
                load_collections(d)
        with self.assertRaises(SchemaError):
            load_collections(os.path.join(d, "does-not-exist"))

    def test_the_shipped_collection_loads(self):
        self.assertEqual(sorted(collections()), ["sits"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
