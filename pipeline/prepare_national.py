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
countries CNTR_RG_10M_2024_4326.geojson (Eurostat GISCO)             small countries outside NUTS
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
SMALL_COUNTRIES = ["MC", "GI", "AD", "SM", "VA", "FO"]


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


def main():
    kind, sources, target = sys.argv[1], sys.argv[2:-1], sys.argv[-1]
    features = read(kind, sources)
    with tempfile.TemporaryDirectory() as folder:
        temp = Path(folder) / "in.geojson"
        temp.write_text(json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8")
        build.pack(temp, target, "code", ["name"])


if __name__ == "__main__":
    main()
