#!/usr/bin/env python3
"""Static checks on the notebook room, the Deer blind and how they are wired into the page. No browser, no network.
(The behaviour is tests/api/browser_blind.js; the sun and moon maths is tests/api/skycalc_test.js.)"""
import json
import os
import re
import unittest

from _h import ROOT


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as fh:
        return fh.read()


def code(js):
    return re.sub(r"/\*.*?\*/", "", js, flags=re.S)


MARKUP_AND_STORAGE = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "XMLHttpRequest", "WebSocket",
                      "sendBeacon", "localStorage", "sessionStorage", "indexedDB", "createElement('script')", "createElement('iframe')",
                      "createElement('img')", "createElement('form')" if False else "createElement('object')")


class NotebookJs(unittest.TestCase):
    def setUp(self):
        self.js = code(read("web", "notebook.js"))

    def test_no_markup_from_data_no_storage_no_other_transport(self):
        for bad in MARKUP_AND_STORAGE:
            self.assertNotIn(bad, self.js)

    def test_one_door_to_the_network_and_only_the_same_origin_api(self):
        self.assertEqual(len(re.findall(r"rawFetch\(", self.js)), 1, "one call site")
        self.assertIn("rawFetch(api + path, init)", self.js)
        self.assertNotRegex(self.js, r"https?://", "no absolute URL anywhere")
        methods = set(re.findall(r"request\('([A-Z]+)'", self.js))
        self.assertEqual(methods, {"GET", "POST", "PATCH", "DELETE"})
        paths = set(re.findall(r"request\('[A-Z]+', ('[^']*'|\"[^\"]*\")", self.js))
        self.assertEqual(paths, {"'/collections'"} | {p for p in paths if p.startswith("'/notebook/'")})
        self.assertIn("if (method !== 'GET') { init.headers['X-HQ-Client'] = 'web'; }", self.js)
        self.assertIn("credentials: 'same-origin'", self.js)

    def test_a_delete_is_always_confirmed_first(self):
        # removeRecord is only reachable from the Confirm button that replaces the actions once Delete was pressed
        self.assertEqual(len(re.findall(r"removeRecord\(", self.js)), 2, "its definition and the one confirm button")
        self.assertIn("st.confirming = r.id; draw();", self.js)
        self.assertIn("Delete this entry? It is hidden, not erased.", self.js)

    def test_every_value_is_drawn_as_text(self):
        # textContent is how text is set on elements; .value is the only other sink (form controls). Never innerText or markup.
        self.assertNotRegex(self.js, r"\.(innerText|outerText)\s*=")
        self.assertIn("e.textContent = String(text)", self.js)


class SkyAndBlind(unittest.TestCase):
    def test_blind_makes_one_get_for_the_coordinates_and_states_no_season_or_rule(self):
        js = code(read("web", "blind.js"))
        for bad in MARKUP_AND_STORAGE:
            self.assertNotIn(bad, js)
        self.assertEqual(sorted(re.findall(r"\bf\(([^,)]*)", js)), ["'/api/homestead'", "SNAPSHOT_URL"], "two GETs: the coordinates and the weather snapshot file")
        self.assertEqual(re.findall(r"SNAPSHOT_URL = '([^']*)'", js), ["data/weather_snapshot.json"])
        self.assertEqual(len(re.findall(r"root\.fetch\(", js)), 2, "the default fetch is root.fetch, wrapped once per door")
        self.assertEqual(re.findall(r"https?://[^'\" ]+", js), ["https://www.michigan.gov/dnr/things-to-do/hunting"])
        raw = read("web", "blind.js")
        literals = [s for s in re.findall(r"'([^'\n]*)'", raw) if re.search(r"(?i)season|bag limit|regulation", s)]
        self.assertEqual(literals, ["Season dates, bag limits and rules change every year and are not kept here: "], literals)
        self.assertNotRegex(raw, r"(?i)(opens|opening day|begins|starts)\s+(on\s+)?(oct|nov|dec|jan|\d)")

    def test_the_collection_config_states_no_season_dates(self):
        raw = read("config", "notebooks", "sits.json")
        d = json.loads(raw)
        self.assertEqual(d["collection"], "sits")
        self.assertNotRegex(raw, r"(?i)(opens|opening day|begins|starts|ends)\s+(on\s+)?(oct|nov|dec|jan|\d)")
        self.assertIn("never states season dates or rules", d["description"])
        names = [f["name"] for f in d["fields"]]
        for needed in ("date", "start_time", "end_time", "stand", "wind_dir", "wind_mph", "temp_f", "sightings", "shot_taken", "harvest_notes", "notes"):
            self.assertIn(needed, names)
        sightings = [f for f in d["fields"] if f["name"] == "sightings"][0]
        self.assertEqual([i["name"] for i in sightings["item_fields"]], ["species", "count", "notes"])
        stand = [f for f in d["fields"] if f["name"] == "stand"][0]
        self.assertEqual(stand["type"], "select", "the stand list is a select whose options live in this file")

    def test_skycalc_is_pure_maths(self):
        js = code(read("web", "skycalc.js"))
        for bad in ("fetch(", "XMLHttpRequest", "WebSocket", "localStorage", "document.", "Date.now"):
            self.assertNotIn(bad, js)


class Page(unittest.TestCase):
    def setUp(self):
        self.page = read("web", "index.html")

    def test_scripts_load_in_order(self):
        order = ["ledger.js", "market.js", "stall.js", "skycalc.js", "notebook.js", "blind.js"]
        idx = [self.page.index('<script src="%s"></script>' % s) for s in order]
        self.assertEqual(idx, sorted(idx))

    def test_the_blind_is_a_building_in_the_same_scene_system(self):
        flat = self.page.replace("\n", "")
        for needle in ("blind:{door:'hitBlind'", "svg:blindRoom", "mat:'bmat'", "focus:'hitBMat'", "crumb:'homestead / deer blind'", "before:loadBlind",
                       "hitRect('hitBlind',", "enter('blind')", "blindRoom.toggleAttribute('hidden',id!=='blind')", "['skyPanel','bookPanel']",
                       "'notebook live'", "['Deer blind','notebook"):
            self.assertIn(needle, flat)
        self.assertNotIn("The Deer blind is planned for phase 3", self.page, "no placeholder toast for a building you can enter")
        for el in ("blindRoom", "skyPanel", "bookPanel", "bookBody", "skyBody", "bBase", "bHit", "bLit"):
            self.assertLess(self.page.index('id="app"'), self.page.index('id="%s"' % el))
        ids = re.findall(r'id="([^"]+)"', self.page)
        self.assertEqual([i for i in set(ids) if ids.count(i) > 1], [], "duplicate element ids")

    def test_the_page_itself_still_fetches_only_the_two_snapshots(self):
        self.assertEqual(sorted(re.findall(r"fetch\('([^']*)'", self.page)), ["data/ledger.json", "data/market_snapshot.json"])

    def test_notebook_css_is_tokens_only(self):
        css = self.page[self.page.index("/* notebook room card"):self.page.index("/* collapsed sections */")]
        self.assertFalse(re.findall(r"#[0-9a-fA-F]{3,8}\b", css))
        self.assertIn(".nb-input[aria-invalid=\"true\"]", css)
        blind = self.page[self.page.index("/* the Deer blind:"):self.page.index("/* notebook room card")]
        self.assertFalse(re.findall(r"#[0-9a-fA-F]{3,8}\b", blind))
        self.assertIn("grid-template-areas:\"stage sky\" \"book sky\"", blind)

    def test_the_barn_and_stall_wiring_is_untouched(self):
        flat = self.page.replace("\n", "")
        for needle in ("barn:{door:'hitBarn'", "stall:{door:'hitMarket'", "after:function(){closeLedger()}", "if(scene==='room'&&!busy){leave();return}"):
            self.assertIn(needle, flat)


if __name__ == "__main__":
    unittest.main(verbosity=1)
