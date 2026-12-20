#!/usr/bin/env python3
"""Rebuilds the states layer from the Excel workbook.

    python3 pipeline/build.py                                   rebuild page/map-data.json
    python3 pipeline/build.py --pack in.geojson out.topojson ID_PROPERTY [KEEP ...]
                                                                shrink a downloaded boundary file

Nothing is written if an error is found; every error is listed at once.
"""
import csv
import datetime
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import geometry as geo
import workbook

ROOT = Path(__file__).resolve().parent.parent
COLOURS = 6
CELL = 1e-4        # output grid in degrees, about 10 m
PACK_METRES = 100   # --pack: largest shift of a border
PACK_ISLET = .2   # --pack: islets below this many km² are dropped


class BuildError(Exception):
    pass


def build(root=ROOT):
    """Return (states layer as a TopoJSON dict, colours by state ID, report lines)."""
    settings = json.loads((root / "settings.json").read_text(encoding="utf-8"))
    states, districts, errors = workbook.read(root / settings["workbook"], settings["sources"])
    notes = []

    # 1. Match every row of the workbook to its shapes.
    pieces, owner, files = {}, {}, {}
    for number, source in enumerate(settings["sources"]):
        file = source["boundaries"]
        if file not in files:
            shapes, props = geo.read_shapes(root / file, source["id_property"])
            for c in settings["cuts"]:
                if c["shape"] in shapes:
                    shapes[c["shape"]], _ = geo.cut(shapes[c["shape"]], c["line"], c["keep"])
            files[file] = {"shapes": shapes, "used": {}, "served": set(), "country": {
                s: source.get("country_code") or props[s][source["country_property"]] for s in shapes}}
        shapes, used = files[file]["shapes"], files[file]["used"]
        for code, d in districts.items():
            if d["source"] != number:
                continue
            found = [s for s in shapes if (s.startswith(code) if source["match"] == "prefix" else s == code)]
            if not found:
                errors.append(f"{d['where']}: code {code} ({d['name']}) is not in {file}.")
            for s in found:
                if s in used:
                    errors.append(f"{d['where']}: {code} covers {s}, which {used[s]} already covers.")
                used[s] = code
                pieces[s] = shapes[s]
                owner[s] = code
                files[file]["served"].add(files[file]["country"][s])
    for f in files.values():
        for s, country in f["country"].items():  # a country that now has its own file is ignored in the old one
            if country in f["served"] and s not in f["used"] and s not in settings["left_out"]:
                notes.append(f"{s} is in no state, so only the plain map shows there.")

    with open(root / settings["capitals"], encoding="utf-8", newline="") as f:
        places = {r["capital"]: (float(r["lon"]), float(r["lat"])) for r in csv.DictReader(f)}
    for s in states.values():
        if s["capital"] not in places:
            errors.append(f"{s['name']}: add the capital {s['capital']} to {settings['capitals']}.")
    if errors:
        raise BuildError(errors)

    # 2. Cut all borders into shared arcs, then merge districts into states along them.
    topo = geo.Topology(pieces, owner.get)
    if topo.overlaps:
        a, b = topo.overlaps[0]
        raise BuildError([f"Shapes {a} and {b} cover the same land. Is a country in two boundary files?"])
    merged_districts = topo.polygons()
    state_of = {c: d["state"] for c, d in districts.items()}
    merged_states = topo.polygons(state_of.get)

    # 3. Who borders whom, and which kind of line each border is.
    neighbours, borders = defaultdict(set), defaultdict(list)
    for i, sides in enumerate(zip(topo.left, topo.right)):
        a, b = (state_of.get(side) for side in sides)
        if a and b and a != b:
            neighbours[a].add(b)
            neighbours[b].add(a)
        borders["district" if a == b else "state" if a and b else "edge"].append([i])
    colours = _colour(states, neighbours, root / settings["colours"], notes)

    # 4. Checks that need the shapes, measured on an equal-area projection.
    flat = [[geo.project(p) for p in arc] for arc in topo.arcs]

    def outline(polys, arcs=flat):
        return [[geo._join(ring, arcs)[:-1] for ring in poly] for poly in polys]

    for key, s in states.items():
        shape, capital = outline(merged_states[key]), geo.project(places[s["capital"]])
        off = 0 if geo.inside(capital, shape) else geo.distance(capital, shape) / 1000
        if off > 10:
            notes.append(f"{s['name']}: the capital {s['capital']} is {off:.0f} km outside the state.")
        main = max(shape, key=lambda p: abs(geo.signed_area(p[0])))
        for code in s["districts"] if len(shape) > 1 else ():  # a whole district cut off from the rest by land
            part = max(outline(merged_districts[code]), key=lambda p: abs(geo.signed_area(p[0])))
            x, y, _ = geo.label_spot([part])
            if geo.inside((x, y), [main]):
                continue
            home = next(n for n, poly in enumerate(shape) if geo.inside((x, y), [poly]))
            ring = [max(i, ~i) for i in merged_states[key][home][0]]  # ~i marks an arc used backwards
            beside = {state_of.get(side) for i in ring for side in (topo.left[i], topo.right[i])} - {key, None}
            if beside:
                notes.append(f"{s['name']}: {districts[code]['name']} ({code}) is separate from the rest and borders "
                             f"{' and '.join(sorted(states[o]['name'] for o in beside))}.")
    for code, d in districts.items():
        measured = geo.area_km2(outline(merged_districts[code]))
        if abs(measured - d["area"]) > 400 and not .75 < measured / d["area"] < 1.33:
            notes.append(f"{d['where']}: {d['name']} has {d['area']:,.0f} km² in the sheet, "
                         f"but its shape measures about {measured:,.0f} km².")

    # 5. Write the layer as one TopoJSON file in longitude and latitude.
    screen = [[geo.mercator(p) for p in arc] for arc in topo.arcs]
    state_items = []
    for key, s in states.items():
        x, y, width = geo.label_spot(outline(merged_states[key], screen))
        spot = geo.from_mercator(x, y)
        state_items.append({"type": "MultiPolygon", "arcs": merged_states[key], "id": key, "properties": {
            "name": s["name"], "local": s["local"] if s["local"] != s["name"] else None,
            "capital": s["capital"], "at": places[s["capital"]],
            "population": s["population"], "area": round(s["area"], 2), "colour": colours[key],
            "label": [round(spot[0], 4), round(spot[1], 4)], "room": round(width, 3),
            "island": not neighbours[key], "note": settings["notes"].get(str(key))}})
    district_items = [{"type": "MultiPolygon", "arcs": merged_districts[c], "id": c, "properties": {
        "name": d["name"], "country": d["country"], "state": d["state"],
        "population": d["population"], "area": round(d["area"], 2)}} for c, d in districts.items()]
    lines = [{"type": "MultiLineString", "id": k, "arcs": v} for k, v in borders.items()]
    data = {
        "type": "Topology",
        "meta": {"title": settings["title"], "opening_view": settings["opening_view"],
                 "built": datetime.date.today().isoformat(), "workbook": Path(settings["workbook"]).name,
                 "states": len(states), "districts": len(districts), "credit": settings["credit"],
                 "countries": sorted({"EL": "GR", "UK": "GB"}.get(c, c) for f in files.values() for c in f["served"])},
        "transform": {"scale": [CELL, CELL], "translate": [0, 0]},
        "objects": {k: {"type": "GeometryCollection", "geometries": v} for k, v in
                    (("states", state_items), ("districts", district_items), ("borders", lines))},
        "arcs": geo.encode_arcs(topo.arcs, CELL)}
    people = sum(s["population"] for s in states.values())
    report = [f"{len(states)} states from {len(districts)} districts in {len({d['country'] for d in districts.values()})} "
              f"countries; {people:,} people, {sum(s['area'] for s in states.values()):,.0f} km².",
              f"{len(notes)} thing(s) to check:" if notes else "Nothing to check."] + [f"- {n}" for n in notes]
    return data, colours, report


def _colour(states, neighbours, path, notes):
    """Give each state one of six colours, never a neighbour's, keeping last time's colours where possible."""
    before = {int(k): v for k, v in json.loads(path.read_text()).items()} if path.exists() else {}

    def attempt(colour):
        use = Counter(colour.values())
        left = set(states) - set(colour)
        while left:
            key = max(left, key=lambda s: (len({colour.get(n) for n in neighbours[s]} - {None}), len(neighbours[s]), -s))
            taken = {colour.get(n) for n in neighbours[key]}
            free = [c for c in range(COLOURS) if c not in taken]
            if not free:
                return None
            near = Counter(colour.get(m) for n in neighbours[key] for m in neighbours[n])
            colour[key] = min(free, key=lambda c: (near[c], use[c], c))
            use[colour[key]] += 1
            left.discard(key)
        return colour

    kept = {}
    for key in sorted(k for k in before if k in states):
        if before[key] not in {kept.get(n) for n in neighbours[key]}:
            kept[key] = before[key]
    result = attempt(dict(kept))
    if result is None:
        notes.append("The old colours no longer fit the new borders, so all states were recoloured.")
        result = attempt({})
    if result is None:
        raise BuildError(["Six colours are not enough for these borders."])
    return result


def pack(source, target, id_property, keep=()):
    """Shrink a downloaded GeoJSON file: shared borders stored once, tiny wiggles and islets removed."""
    shapes, props = geo.read_shapes(source, id_property)
    topo = geo.Topology(shapes, lambda s: s)
    topo.simplify(PACK_METRES, PACK_ISLET)
    items = [{"type": "MultiPolygon", "arcs": polys, "properties": {k: props[s][k] for k in (id_property, *keep)}}
             for s, polys in topo.polygons().items()]
    data = {"type": "Topology", "transform": {"scale": [CELL, CELL], "translate": [0, 0]},
            "objects": {"shapes": {"type": "GeometryCollection", "geometries": items}},
            "arcs": geo.encode_arcs(topo.arcs, CELL)}
    _write(Path(target), data)
    lost = sorted(set(shapes) - set(topo.polygons()))
    print(f"{len(items)} shapes, {sum(map(len, topo.arcs)):,} points, {Path(target).stat().st_size // 1024} KB"
          + (f"; lost: {', '.join(lost)}" if lost else ""))


def _write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def main():
    if sys.argv[1:2] == ["--pack"]:
        pack(*sys.argv[2:5], keep=sys.argv[5:])
        return
    try:
        data, colours, report = build()
    except BuildError as e:
        sys.exit("The map was not rebuilt. Please fix:\n" + "\n".join(f"- {x}" for x in e.args[0]))
    settings = json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))
    _write(ROOT / settings["output"], data)
    (ROOT / settings["colours"]).write_text(json.dumps({str(k): colours[k] for k in sorted(colours)}))
    print("\n".join(report))
    print(f"Wrote {settings['output']} ({(ROOT / settings['output']).stat().st_size // 1024} KB).")


if __name__ == "__main__":
    main()
