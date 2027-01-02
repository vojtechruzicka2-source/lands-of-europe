#!/usr/bin/env python3
"""Turns downloaded national boundary files into the compact files in data/national/.

Run once per source, when a source is added or replaced. Every output feature has two properties, `code` and
`name`; settings.json says which of the two the workbook's rows are matched against.

    python3 pipeline/prepare_national.py KIND SOURCE... TARGET

KIND      SOURCE                                                    what it holds
cz-orp    orp.geojson (github.com/miraysanver/cz-municipal-data,    Czech ORP, from RÚIAN (ČÚZK)
          data/hranice)
sk-okres  districts_epsg_4326.geojson (github.com/drakh/           Slovak okresy, from ZBGIS (ÚGKK SR)
          slovakia-gps-data, GeoJSON/epsg_4326)
hu-jaras  all files of GeoJSON/l40-district                          Hungarian járások, from OpenStreetMap
          (github.com/integralvision/geo-data-hungary)
at-bezirk bezirke_95_geo.json (github.com/ginseng666/              Austrian Bezirke, from Statistik Austria
          GeoJSON-TopoJSON-Austria, 2021/simplified-95)
ch-bezirk swissBOUNDARIES3D_1_1_TLM_BEZIRKSGEBIET.shp, 2014        Swiss districts, from swisstopo
          (github.com/greenore/swiss-maps, src/swissBOUNDARIES3D)
gr-unit   greecePrefecturesUnits.geojson                             Greek regional units
          (github.com/peterdsp/greece-prefectures-and-units)
countries CNTR_RG_10M_2024_4326.geojson (Eurostat GISCO)             small countries outside NUTS (no islet dropped)
ba        geo-2013.json teritorije.json stanari.geojson              Bosnia and Herzegovina: the ten FBiH cantons,
          (github.com/vvnikola3/popisna-mapa-cg, public/data/ba;     the RS municipalities and Brčko, from geoBoundaries
          data/osm/stanari.geojson: OSM relation 11507203)                    (2013); Stanari (2014) cut out of Doboj from OSM
me        geo-2023.json (popisna-mapa-cg, public/data/me)            Montenegro's 25 municipalities: simplemaps, Zeta
                                                                     from OSM
mk        geo-2021.json (popisna-mapa-cg, public/data/mk)            North Macedonia's 80 municipalities: geoBoundaries,
                                                                     Kičevo as merged in 2013
rs        geo-2022.json teritorije.json (popisna-mapa-cg,            Serbia's municipalities: geoBoundaries and OSM; a
          public/data/rs)                                            city made of several, as "Grad Užice"
"""
import json
import math
import struct
import sys
import tempfile
from pathlib import Path

import build

# Graubünden replaced its districts with regions in 2016, keeping their areas; the 2014 file still has the
# old names. Today's BFS numbers, by the 2014 name.
GRAUBUENDEN = {"Albula": 1841, "Bernina": 1842, "Inn": 1843, "Imboden": 1844, "Landquart": 1845, "Maloja": 1846,
               "Moesa": 1847, "Plessur": 1848, "Prättigau/Davos": 1849, "Surselva": 1850, "Hinterrhein": 1851}
SMALL_COUNTRIES = ["MC", "GI", "AD", "SM", "VA", "FO", "IM", "JE", "GG"]


def feature(code, name, geometry):
    return {"type": "Feature", "properties": {"code": str(code), "name": name}, "geometry": geometry}


def geojson_features(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))["features"]


def read(kind, sources):
    if kind == "cz-orp":
        return [feature(f["properties"]["kod"], f["properties"]["nazev"], f["geometry"]) for f in geojson_features(sources[0])]
    if kind == "sk-okres":
        return [feature(f["properties"]["IDN3"], f["properties"]["NM3"], f["geometry"]) for f in geojson_features(sources[0])]
    if kind == "hu-jaras":
        return [feature(f["properties"]["ksh"], f["properties"]["name"], f["geometry"])
                for path in sources for f in geojson_features(path)]
    if kind == "at-bezirk":
        # Vienna comes twice: whole (900) and as its 23 city districts (901-923). Keep it whole.
        return [feature(f["properties"]["iso"], f["properties"]["name"], f["geometry"]) for f in geojson_features(sources[0])
                if not 901 <= int(f["properties"]["iso"]) <= 923]
    if kind == "gr-unit":
        return [feature(f["properties"]["id"], f["properties"]["name"].title(), f["geometry"]) for f in geojson_features(sources[0])]
    if kind == "countries":
        return [feature(f["properties"]["CNTR_ID"], f["properties"]["NAME_ENGL"], f["geometry"])
                for f in geojson_features(sources[0]) if f["properties"]["CNTR_ID"] in SMALL_COUNTRIES]
    if kind in ("me", "mk"):
        return [feature(f["properties"]["id"], f["properties"]["name"], f["geometry"]) for f in geojson_features(sources[0])]
    if kind == "ba":
        return bosnia(*sources)
    if kind == "rs":
        return serbia(*sources)
    if kind == "ch-bezirk":
        out = []
        for record, rings in shapefile(sources[0]):
            name, number = record["NAME"], int(record["BEZIRKSNUM"])
            if int(record["KANTONSNUM"]) == 18:
                number = GRAUBUENDEN[name]
            polys = group([[lv03(p) for p in ring] for ring in rings])
            out.append(feature(number, name, {"type": "MultiPolygon", "coordinates": polys}))
        return out
    sys.exit(f"Unknown kind {kind}")


def bosnia(municipalities, registry, stanari):
    """FBiH municipalities merge into their cantons (packing joins features with one code); RS municipalities and
    Brčko stay as they are. Stanari, split from Doboj in 2014, is cut out of the 2013 Doboj."""
    import clip
    import pieces
    places = json.loads(Path(registry).read_text(encoding="utf-8"))
    cantons = {o["id"]: o["naziv"] for o in places["okruzi"] if o.get("entitet") == "FBIH"}
    home = {o["id"]: o["okrug"] for o in places["opstine"] if o.get("osnovana") == 1995}
    out, doboj = [], None
    for f in geojson_features(municipalities):
        code, name = f["properties"]["id"], f["properties"]["name"]
        area = home[code]
        if area in cantons:
            out.append(feature(area, cantons[area], f["geometry"]))
        else:  # RS and Brčko; "Kupres (RS)" and "Trnovo (RS)" are plain names once the FBiH ones are in cantons
            out.append(feature(code, name.replace(" (RS)", ""), f["geometry"]))
            if name == "Doboj":
                doboj = out[-1]
    grid = lambda g: pieces.to_grid(g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]])
    degrees = lambda polys: {"type": "MultiPolygon", "coordinates": [[[[x / pieces.SCALE, y / pieces.SCALE] for x, y in r]
                                                                      for r in p] for p in polys]}
    cut = geojson_features(stanari)[0]["geometry"]
    inside = clip.one("intersect", grid(cut), grid(doboj["geometry"]))
    doboj["geometry"] = degrees(clip.one("difference", grid(doboj["geometry"]), inside))
    out.append(feature("BA-STANARI", "Stanari", degrees(inside)))
    return out


def serbia(municipalities, registry):
    """A city of several municipalities (Novi Sad, Užice, Niš ...) is one unit, "Grad <city>"; the rest as they are.
    Packing joins features with one code."""
    places = json.loads(Path(registry).read_text(encoding="utf-8"))["opstine"]
    city = {o["id"]: o.get("grad") for o in places}
    size = {}
    for c in city.values():
        size[c] = size.get(c, 0) + 1
    out = []
    for f in geojson_features(municipalities):
        code, name = f["properties"]["id"], f["properties"]["name"]
        c = city.get(code)
        out.append(feature(f"grad-{c}", f"Grad {c}", f["geometry"]) if c and size[c] > 1 else feature(code, name, f["geometry"]))
    return out


def lv03(point):
    """Swiss LV03 to WGS84, swisstopo's approximate formulas (about 1 m)."""
    y, x = (point[0] - 600000) / 1e6, (point[1] - 200000) / 1e6
    lon = 2.6779094 + 4.728982 * y + 0.791484 * y * x + 0.1306 * y * x * x - 0.0436 * y ** 3
    lat = 16.9023892 + 3.238272 * x - 0.270978 * y * y - 0.002528 * x * x - 0.0447 * y * y * x - 0.0140 * x ** 3
    return [round(lon * 100 / 36, 6), round(lat * 100 / 36, 6)]


def group(rings):
    """Shapefile rings in one list: outer rings run clockwise, holes anticlockwise. Returns polygons."""
    area = lambda r: sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(r, r[1:] + r[:1]))
    outers = [[r] for r in rings if area(r) < 0]
    for hole in (r for r in rings if area(r) >= 0):
        home = next((o for o in outers if _inside(hole[0], o[0])), outers[0])
        home.append(hole)
    return outers


def _inside(p, ring):
    x, y, hit = p[0], p[1], False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def shapefile(path):
    """Minimal reader for polygon shapefiles (types 5, 15, 25) with their .dbf attributes."""
    shp, dbf = Path(path).read_bytes(), Path(path).with_suffix(".dbf").read_bytes()
    count, head, size = struct.unpack("<IHH", dbf[4:12])
    fields, at = [], 32
    while dbf[at] != 0x0D:
        fields.append((dbf[at:at + 11].split(b"\0")[0].decode(), dbf[at + 16]))
        at += 32
    records = []
    for n in range(count):
        row, pos, rec = dbf[head + n * size + 1: head + (n + 1) * size], 0, {}
        for name, width in fields:
            raw = row[pos:pos + width]
            try:
                rec[name] = raw.decode("utf-8").strip()
            except UnicodeDecodeError:
                rec[name] = raw.decode("latin-1").strip()
            pos += width
        records.append(rec)
    at, n = 100, 0
    while at < len(shp):
        length = struct.unpack(">I", shp[at + 4:at + 8])[0] * 2
        body = shp[at + 8: at + 8 + length]
        at += 8 + length
        kind = struct.unpack("<i", body[:4])[0]
        if kind in (5, 15, 25):
            parts, points = struct.unpack("<ii", body[36:44])
            starts = list(struct.unpack(f"<{parts}i", body[44:44 + 4 * parts])) + [points]
            xy = struct.unpack(f"<{2 * points}d", body[44 + 4 * parts: 44 + 4 * parts + 16 * points])
            pts = list(zip(xy[::2], xy[1::2]))
            yield records[n], [list(map(list, pts[a:b])) for a, b in zip(starts, starts[1:])]
        n += 1


def without_overlaps(features):
    """Where two units of a source overlap, the later one loses the shared part (packing needs clean borders)."""
    import clip
    import geometry as geo
    import pieces
    shapes = {}
    for f in features:
        g = f["geometry"]
        shapes.setdefault(f["properties"]["code"], []).extend(
            pieces.to_grid(g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]))
    merged = {k for k in shapes if sum(f["properties"]["code"] == k for f in features) > 1}
    for k in merged:  # several features with one code, such as the municipalities of a canton: one shape
        shapes[k] = clip.one("union", shapes[k])
    found = geo.Topology({k: [[[(x / pieces.SCALE, y / pieces.SCALE) for x, y in r] for r in p] for p in v]
                          for k, v in shapes.items()}, lambda k: k).overlaps
    for first, second in sorted(set(found)):
        if first == second:
            continue
        shapes[second] = clip.one("difference", shapes[second], shapes[first])
        print(f"{second} overlapped {first}; the overlap stays with {first}.")
    if not found and not merged:
        return features
    names = {f["properties"]["code"]: f["properties"]["name"] for f in features}
    return [feature(k, names[k], {"type": "MultiPolygon", "coordinates": [[[[x / pieces.SCALE, y / pieces.SCALE]
            for x, y in r] for r in p] for p in v]}) for k, v in shapes.items()]


def main():
    kind, sources, target = sys.argv[1], sys.argv[2:-1], sys.argv[-1]
    features = without_overlaps(read(kind, sources))
    with tempfile.TemporaryDirectory() as folder:
        temp = Path(folder) / "in.geojson"
        temp.write_text(json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8")
        build.pack(temp, target, "code", ["name"], islet=0 if kind == "countries" else build.PACK_ISLET)


if __name__ == "__main__":
    main()
