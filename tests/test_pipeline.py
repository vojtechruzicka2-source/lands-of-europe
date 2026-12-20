"""Run with: python3 -m unittest discover tests   (from the europe-map folder)"""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import build  # noqa: E402
import geometry as geo  # noqa: E402


class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.colours, cls.report = build.build()

    def broken(self, change, settings=None):
        """Build a copy with a changed workbook and return the errors."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(ROOT / "data", root / "data")
            config = json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))
            (settings or (lambda c: None))(config)
            (root / "settings.json").write_text(json.dumps(config), encoding="utf-8")
            path = root / config["workbook"]
            path.chmod(0o644)
            book = openpyxl.load_workbook(path)
            change(book)
            book.save(path)
            with self.assertRaises(build.BuildError) as caught:
                build.build(root)
            return "\n".join(caught.exception.args[0])

    def test_projection_matches_published_point(self):
        x, y = geo.project((5, 50))
        self.assertAlmostEqual(x, 3962799.45, 1)
        self.assertAlmostEqual(y, 2999718.85, 1)

    def test_totals_match_excel(self):
        book = openpyxl.load_workbook(ROOT / "data/Lands_of_Europe.xlsx", data_only=True)
        excel = {r[0]: r for r in book["summary"].iter_rows(min_row=2, values_only=True) if r[0]}
        states = self.data["objects"]["states"]["geometries"]
        self.assertEqual({s["id"] for s in states}, set(excel))
        for s in states:
            row, p = excel[s["id"]], s["properties"]
            self.assertEqual((p["name"], p["capital"], p["population"]), (row[2], row[5], row[7]))
            self.assertAlmostEqual(p["area"], row[6], 1)

    def test_states_cover_exactly_their_districts(self):
        arcs = [[geo.project(p) for p in geo._decode(a, self.data["transform"])] for a in self.data["arcs"]]

        def size(g):
            return geo.area_km2([[geo._join(r, arcs)[:-1] for r in p] for p in g["arcs"]])
        parts = {}
        for d in self.data["objects"]["districts"]["geometries"]:
            parts[d["properties"]["state"]] = parts.get(d["properties"]["state"], 0) + size(d)
        for s in self.data["objects"]["states"]["geometries"]:
            self.assertAlmostEqual(size(s), parts[s["id"]], delta=.5, msg=s["properties"]["name"])

    def test_neighbours_never_share_a_colour(self):
        sides = {}
        for s in self.data["objects"]["states"]["geometries"]:
            for poly in s["arcs"]:
                for ring in poly:
                    for i in ring:
                        sides.setdefault(max(i, ~i), set()).add((s["id"], s["properties"]["colour"]))
        for pair in sides.values():
            self.assertEqual(len(pair), len({c for _, c in pair}))

    def test_unknown_code_is_named(self):
        def change(book):
            book["NUTS data"]["B2"] = "DEZZ9"
        self.assertIn("NUTS data row 2: code DEZZ9", self.broken(change))

    def test_duplicate_code_unknown_state_and_bad_number(self):
        def change(book):
            sheet = book["NUTS data"]
            sheet["B3"] = sheet["B2"].value
            sheet["F4"] = 999
            sheet["D5"] = "n/a"
        errors = self.broken(change)
        self.assertIn("already appears in NUTS data row 2", errors)
        self.assertIn("points to state '999'", errors)
        self.assertIn("POPULATION", errors)

    def test_code_covered_twice(self):
        def change(book):
            book["NUTS data"].append(["Netherlands", "NL131", "Noord-Drenthe", 190000, 900, 9])
        self.assertIn("already covers", self.broken(change))

    def test_new_capital_needs_coordinates(self):
        def change(book):
            book["summary"]["F2"] = "Bonn"
        self.assertIn("add the capital Bonn", self.broken(change))

    def test_country_moves_to_its_own_tab_and_file(self):
        """Ireland from a separate file whose borders differ slightly, as a national source would."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(ROOT / "data", root / "data")
            config = json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))
            book = openpyxl.load_workbook(root / config["workbook"])
            old, new = book["NUTS data"], book.create_sheet("Ireland")
            new.append([c.value for c in old[1]])
            for n in range(old.max_row, 1, -1):
                if old.cell(n, 1).value == "Ireland":
                    row = [c.value for c in old[n]]
                    new.append([row[0], row[1].replace("IE0", "County "), *row[2:]])
                    old.delete_rows(n)
            book.save(root / config["workbook"])
            shapes, _ = geo.read_shapes(ROOT / config["sources"][0]["boundaries"], "NUTS_ID")
            features = [{"type": "Feature", "properties": {"CODE": s.replace("IE0", "County ")},
                         "geometry": {"type": "MultiPolygon", "coordinates": [
                             [[(x + .003, y - .002) for x, y in ring + ring[:1]] for ring in poly] for poly in polys]}}
                        for s, polys in shapes.items() if s.startswith("IE")]
            (root / "data/ireland.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": features}))
            config["sources"].append({"sheet": "Ireland", "boundaries": "data/ireland.geojson", "id_property": "CODE",
                                      "country_code": "IE", "match": "exact"})
            (root / "settings.json").write_text(json.dumps(config), encoding="utf-8")
            data, _, report = build.build(root)
        self.assertEqual(data["meta"]["districts"], self.data["meta"]["districts"])
        self.assertFalse([line for line in report if "no state" in line])
        self.assertIn("County 61", [d["id"] for d in data["objects"]["districts"]["geometries"]])

    def test_missing_district_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(ROOT / "data", root / "data")
            shutil.copy(ROOT / "settings.json", root)
            book = openpyxl.load_workbook(root / "data/Lands_of_Europe.xlsx")
            code = book["NUTS data"]["B2"].value
            book["NUTS data"].delete_rows(2)
            book.save(root / "data/Lands_of_Europe.xlsx")
            _, _, report = build.build(root)
        self.assertTrue(any(line.startswith(f"- {code} is in no state") for line in report))

    def test_country_left_in_two_tabs(self):
        def change(book):
            tab = book.create_sheet("Ireland")
            tab.append(["COUNTRY", "NUTS", "DISTRICT", "POPULATION", "AREA", "LAND"])
            tab.append(["Ireland", "IE-D", "Dublin", 1500000, 922, 138])

        def settings(config):
            config["sources"].append({**config["sources"][0], "sheet": "Ireland", "match": "exact"})
        self.assertIn("Ireland is already in tab 'NUTS data'", self.broken(change, settings))


if __name__ == "__main__":
    unittest.main()
