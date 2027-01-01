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
import workbook  # noqa: E402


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
            book = openpyxl.load_workbook(path, data_only=True)  # a saved copy keeps values, not formulas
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
            self.assertEqual((p["name"], p["capital"], p["population"]),
                             (" ".join(row[2].split()), " ".join(row[5].split()), row[7]))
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
            book["NUTS3 data"]["B2"] = "DEZZ9"
        self.assertIn("NUTS3 data row 2: code DEZZ9", self.broken(change))

    def test_duplicate_code_unknown_state_and_bad_number(self):
        def change(book):
            sheet = book["NUTS3 data"]
            sheet["B3"] = sheet["B2"].value
            sheet["F4"] = 999
            sheet["D5"] = "n/a"
        errors = self.broken(change)
        self.assertIn("already appears in NUTS3 data row 2", errors)
        self.assertIn("points to state '999'", errors)
        self.assertIn("POPULATION", errors)

    def test_code_covered_twice(self):
        def change(book):
            book["NUTS3 data"].append(["Netherlands", "NL13", "Drenthe", 190000, 900, 9])
        self.assertIn("already covers", self.broken(change))

    def test_new_capital_needs_coordinates(self):
        def change(book):
            book["summary"]["F2"] = "Bonn"
        self.assertIn("add the capital Bonn", self.broken(change))

    def test_missing_district_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(ROOT / "data", root / "data")
            shutil.copy(ROOT / "settings.json", root)
            book = openpyxl.load_workbook(root / "data/Lands_of_Europe.xlsx", data_only=True)
            code = book["NUTS3 data"]["B2"].value
            book["NUTS3 data"].delete_rows(2)
            book.save(root / "data/Lands_of_Europe.xlsx")
            _, _, report = build.build(root)
        self.assertTrue(any(line.startswith(f"- {code} is in no state") for line in report))

    def test_country_left_in_two_tabs(self):
        def change(book):
            book["NUTS3 data"].append(["Kosovo", "XK001", "Ferizaj", 180000, 1030, 177])
        errors = self.broken(change)
        self.assertIn("Kosovo is already in tab 'NUTS3 data'", errors)
        self.assertIn("already covers", errors)

    # ---- regions cut along national lines, and countries outside NUTS ----

    def measured(self):
        arcs = [[geo.project(p) for p in geo._decode(a, self.data["transform"])] for a in self.data["arcs"]]
        return {d["id"]: geo.area_km2([[geo._join(r, arcs)[:-1] for r in p] for p in d["arcs"]])
                for d in self.data["objects"]["districts"]["geometries"]}

    def divided(self):
        """What the workbook cuts into units, with the NUTS outline of each (none for Bosnia)."""
        nuts, _ = geo.read_shapes(ROOT / "data/nuts3_2024_1m.topojson", "NUTS_ID")
        settings = json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))
        _, _, divided, _ = workbook.read(ROOT / "data/Lands_of_Europe.xlsx", settings["sources"])
        return {code: [p for k, v in nuts.items() if k.startswith(code) for p in v] for code in divided}

    def test_units_fill_their_region(self):
        size = self.measured()
        for parent, outline in self.divided().items():
            units = [v for k, v in size.items() if k.startswith(parent + "-")]
            self.assertTrue(units and all(v > 1 for v in units), parent)
            if outline:
                whole = geo.area_km2([[[geo.project(p) for p in r] for r in poly] for poly in outline])
                self.assertAlmostEqual(sum(units), whole, delta=whole * .002, msg=parent)
            else:  # Bosnia and Herzegovina, fitted between its NUTS neighbours: 51,197 km², and a little sea at Neum
                self.assertAlmostEqual(sum(units), 51197, delta=51197 * .01, msg=parent)

    def test_no_stray_lines_inside_cut_regions(self):
        """Every border inside a cut region has a district on both sides: no slivers, no gaps."""
        outlines = {k: v for k, v in self.divided().items() if v}
        arcs = [geo._decode(a, self.data["transform"]) for a in self.data["arcs"]]
        edges = next(b for b in self.data["objects"]["borders"]["geometries"] if b["id"] == "edge")["arcs"]
        stray = []
        for (i,) in edges:
            for a, b in zip(arcs[i], arcs[i][1:]):
                mx, my, dx, dy = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, b[0] - a[0], b[1] - a[1]
                n = max(abs(dx), abs(dy)) or 1
                off = (-dy / n * .0005, dx / n * .0005)  # about 40 m to each side
                for parent, outline in outlines.items():
                    if all(geo.inside((mx + s * off[0], my + s * off[1]), outline) for s in (1, -1)):
                        stray.append((parent, a, b))
        self.assertEqual(stray, [])

    def test_unit_named_wrongly(self):
        def change(book):
            sheet = book["non-NUTS data"]
            for row in sheet.iter_rows(min_row=2):
                if row[1].value == "ME":
                    row[3].value = "Nowhere"
                    break
        self.assertIn("no unit(s) called Nowhere", self.broken(change))

    def test_small_countries_fill_their_gaps(self):
        size = self.measured()
        self.assertAlmostEqual(size["VA"], .44, delta=.1)
        self.assertAlmostEqual(size["SM"], 61, delta=3)
        self.assertAlmostEqual(size["AD"], 468, delta=10)
        self.assertGreater(size["XK"], 10000)  # Kosovo comes from the NUTS file

    def test_region_marked_for_cutting_needs_units(self):
        def change(book):
            book["NUTS3 data"]["F2"] = "parsed"
        self.assertIn("but no row of the sub-NUTS tab divides it", self.broken(change))

    def test_unit_of_a_region_not_marked_for_cutting(self):
        def change(book):
            sheet = book["sub-NUTS data"]
            sheet.append(["Germany", "DEA2D", "Kreis", "5334", "Aachen", 250000, 160, 1])
        self.assertIn("DEA2D is not marked 'parsed'", self.broken(change))

    def test_unknown_unit_is_named(self):
        def change(book):
            sheet = book["sub-NUTS data"]
            for row in sheet.iter_rows(min_row=2):
                if row[0].value == "Slovakia":
                    row[3].value = 999
                    break
        self.assertIn("unit 999", self.broken(change))


if __name__ == "__main__":
    unittest.main()
