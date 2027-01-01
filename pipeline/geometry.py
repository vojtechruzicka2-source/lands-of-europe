"""Geometry helpers in plain Python: projection, shared-border topology, merging, label spots.

Shapes are kept as {id: [polygon, ...]}, polygon = [outer ring, hole, ...],
ring = [(x, y), ...] without a repeated last point. Eurostat files share their
border vertices exactly, so two neighbours always meet on the same points.
"""
import json
import math
from collections import defaultdict

GRID = 5  # decimals kept for lon/lat (about 1 m); the same for every file so borders still meet


# ---------- reading and writing boundary files ----------

def read_shapes(path, id_property):
    """Read a GeoJSON or packed TopoJSON file into {id: polygons} and {id: properties}."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    shapes, props = defaultdict(list), {}
    if data["type"] == "Topology":
        arcs = [_decode(arc, data["transform"]) for arc in data["arcs"]]
        items = [(g["properties"], [[_join(r, arcs) for r in p] for p in g["arcs"]])
                 for g in data["objects"]["shapes"]["geometries"]]
    else:
        items = []
        for feature in data["features"]:
            geom = feature["geometry"]
            polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
            items.append((feature["properties"], polys))
    for properties, polys in items:
        key = str(properties[id_property])
        props[key] = properties
        for poly in polys:
            rings = [_clean(ring) for ring in poly]
            if len(rings[0]) > 2:
                shapes[key].append([r for r in rings if len(r) > 2])
    return dict(shapes), props


def _clean(ring):
    out = []
    for x, y in ring:
        p = (round(x, GRID), round(y, GRID))
        if not out or out[-1] != p:
            out.append(p)
    if len(out) > 1 and out[0] == out[-1]:
        out.pop()
    changed = True
    while changed and len(out) > 2:  # remove spikes, where a border runs out and straight back
        changed = False
        for i in range(len(out)):
            if out[i - 2] == out[i]:  # out[i - 1] is the tip; drop it and one copy of its base
                out = out[i + 1:] + out[:max(0, i - 1)] if i >= 2 else [p for n, p in enumerate(out) if n not in ((i - 1) % len(out), i)]
                changed = True
                break
    return out


def _decode(arc, transform):
    (kx, ky), (tx, ty) = transform["scale"], transform["translate"]
    x = y = 0
    out = []
    for dx, dy in arc:
        x, y = x + dx, y + dy
        out.append((x * kx + tx, y * ky + ty))
    return out


def _join(refs, arcs):
    ring = []
    for i in refs:
        pts = arcs[i] if i >= 0 else arcs[~i][::-1]
        ring.extend(pts[1:] if ring else pts)
    return ring


def encode_arcs(arcs, scale):
    """Arcs as TopoJSON integer steps on a grid of the given size."""
    out = []
    for arc in arcs:
        px = py = 0
        steps = []
        for x, y in arc:
            qx, qy = round(x / scale), round(y / scale)
            if not steps or (qx, qy) != (px, py):
                steps.append([qx - px, qy - py])
            px, py = qx, qy
        if len(steps) == 1:
            steps.append([0, 0])
        out.append(steps)
    return out


# ---------- projection: ETRS89-LAEA Europe, EPSG:3035 (equal area, metres) ----------

_A, _F = 6378137.0, 1 / 298.257222101
_E2 = _F * (2 - _F)
_E = math.sqrt(_E2)
_LON0, _LAT0 = math.radians(10), math.radians(52)


def _q(lat):
    s = math.sin(lat)
    return (1 - _E2) * (s / (1 - _E2 * s * s) - math.log((1 - _E * s) / (1 + _E * s)) / (2 * _E))


_QP = _q(math.pi / 2)
_RQ = _A * math.sqrt(_QP / 2)
_B0 = math.asin(_q(_LAT0) / _QP)
_D = _A * math.cos(_LAT0) / math.sqrt(1 - _E2 * math.sin(_LAT0) ** 2) / (_RQ * math.cos(_B0))


def project(point):
    lon, lat = math.radians(point[0]) - _LON0, math.radians(point[1])
    b = math.asin(max(-1, min(1, _q(lat) / _QP)))
    k = _RQ * math.sqrt(2 / (1 + math.sin(_B0) * math.sin(b) + math.cos(_B0) * math.cos(b) * math.cos(lon)))
    return (4321000 + k * _D * math.cos(b) * math.sin(lon),
            3210000 + k / _D * (math.cos(_B0) * math.sin(b) - math.sin(_B0) * math.cos(b) * math.cos(lon)))


def mercator(point):
    """Web map position with both axes in degrees of longitude, so a level line on screen is level here."""
    return point[0], math.degrees(math.log(math.tan(math.pi / 4 + math.radians(point[1]) / 2)))


def from_mercator(x, y):
    return x, math.degrees(2 * math.atan(math.exp(math.radians(y))) - math.pi / 2)


def signed_area(ring):
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1])) / 2


def area_km2(polygons):
    return sum(abs(signed_area(p[0])) - sum(abs(signed_area(h)) for h in p[1:]) for p in polygons) / 1e6


# ---------- cutting one shape along a line ----------

def cut(polygons, line, keep):
    """Cut the polygon that the line crosses; return (side holding the point `keep`, other side)."""
    for n, poly in enumerate(polygons):
        ring, hits = poly[0], []
        for i, a in enumerate(ring):
            b = ring[(i + 1) % len(ring)]
            for j, (c, d) in enumerate(zip(line, line[1:])):
                t = _cross(a, b, c, d)
                if t:
                    hits.append((i, t[0], j, t[1], (round(a[0] + t[0] * (b[0] - a[0]), GRID),
                                                    round(a[1] + t[0] * (b[1] - a[1]), GRID))))
        if len(hits) != 2:
            continue
        first, second = sorted(hits, key=lambda h: (h[2], h[3]))
        middle = [first[4]] + [tuple(p) for p in line[first[2] + 1:second[2] + 1]] + [second[4]]
        sides = []
        for start, end, path in ((second, first, middle), (first, second, middle[::-1])):
            side, i = list(path), start[0]
            while True:
                i = (i + 1) % len(ring)
                side.append(ring[i])
                if i == end[0]:
                    break
            sides.append(side)
        sides.sort(key=lambda s: not inside(keep, [[s]]))
        rest = polygons[:n] + polygons[n + 1:]
        return rest + [[sides[0]]], [[sides[1]]]
    raise ValueError("the dividing line must cross the outline exactly twice")


def _cross(a, b, c, d):
    den = (b[0] - a[0]) * (d[1] - c[1]) - (b[1] - a[1]) * (d[0] - c[0])
    if den == 0:
        return None
    t = ((c[0] - a[0]) * (d[1] - c[1]) - (c[1] - a[1]) * (d[0] - c[0])) / den
    u = ((c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0])) / den
    return (t, u) if 0 <= t < 1 and 0 <= u < 1 else None


# ---------- topology: every border stored once, with the area on each side ----------

class Topology:
    """Borders cut into arcs. left[i] and right[i] name the area on each side (None = sea)."""

    def __init__(self, shapes, area_of, sides=None):
        """shapes: {piece: polygons}; area_of(piece): the area that piece is merged into.

        sides: more borders given directly, as {(a, b): piece on the left of a → b}."""
        side = dict(sides or {})
        self.overlaps = []
        for piece, polygons in shapes.items():
            for poly in polygons:
                for n, ring in enumerate(poly):
                    if (signed_area(ring) > 0) == (n > 0):  # outer rings run one way, holes the other
                        ring = ring[::-1]
                    for edge in zip(ring, ring[1:] + ring[:1]):
                        if edge in side:
                            self.overlaps.append((side[edge], piece))
                        side[edge] = piece
        owner = {e: area_of(p) for e, p in side.items()}
        border = {e: a for e, a in owner.items() if owner.get((e[1], e[0])) != a}
        links = defaultdict(set)
        for a, b in border:
            links[a].add(b)
            links[b].add(a)
        self.arcs, self.left, self.right = [], [], []
        done = set()

        def trace(a, b):
            arc = [a, b]
            done.update(((a, b), (b, a)))
            while len(links[b]) == 2 and b != arc[0]:
                a, b = b, next(p for p in links[b] if p != a)
                arc.append(b)
                done.update(((a, b), (b, a)))
            self.arcs.append(arc)
            self.left.append(border.get((arc[0], arc[1])))
            self.right.append(border.get((arc[1], arc[0])))

        for node in links:
            if len(links[node]) != 2:
                for nxt in links[node]:
                    if (node, nxt) not in done:
                        trace(node, nxt)
        for node in links:  # closed loops, such as islands
            for nxt in links[node]:
                if (node, nxt) not in done:
                    trace(node, nxt)

    def simplify(self, metres, islet_km2):
        """Drop points that move a border by less than `metres`, and islets below a size.

        Works on the shared borders, so neighbours still meet exactly afterwards.
        """
        keep = []
        for i, arc in enumerate(self.arcs):
            flat = [project(p) for p in arc]
            if arc[0] == arc[-1]:
                alone = self.left[i] is None or self.right[i] is None
                if alone and area_km2([[flat[:-1]]]) < islet_km2:
                    continue
                far = max(range(len(flat)), key=lambda n: math.dist(flat[0], flat[n]))
                parts = [_thin(flat[:far + 1], metres), [far + n for n in _thin(flat[far:], metres)]]
                kept = sorted(set(parts[0] + parts[1]))
                if len(kept) < 4:
                    kept = sorted({*kept, far // 2, (far + len(flat) - 1) // 2})
            else:
                kept = _thin(flat, metres)
            keep.append((i, [arc[n] for n in kept]))
        self.left, self.right = [self.left[i] for i, _ in keep], [self.right[i] for i, _ in keep]
        self.arcs = [arc for _, arc in keep]

    def polygons(self, group=lambda area: area):
        """Merge areas into groups. Returns {group: [[ring of arc numbers, hole, ...], ...]}."""
        starts = defaultdict(lambda: defaultdict(list))
        for i in range(len(self.arcs)):
            l, r = (None if s is None else group(s) for s in (self.left[i], self.right[i]))
            if l == r:
                continue
            if l is not None:
                starts[l][self.arcs[i][0]].append(i)
            if r is not None:
                starts[r][self.arcs[i][-1]].append(~i)
        return {g: self._assemble(s) for g, s in starts.items()}

    def points(self, refs):
        return _join(refs, self.arcs)[:-1]

    def _ends(self, i):
        arc = self.arcs[i] if i >= 0 else self.arcs[~i][::-1]
        return arc

    def _assemble(self, starts):
        rings = []
        for node in list(starts):
            while starts[node]:
                ref = starts[node].pop()
                ring, first = [ref], node
                while True:
                    arc = self._ends(ring[-1])
                    here = arc[-1]
                    if here == first:
                        break
                    options = starts[here]
                    # where an area touches itself in one point, take the sharpest turn inward
                    best = max(options, key=lambda i: self._turn(arc[-2], here, self._ends(i)[1]))
                    options.remove(best)
                    ring.append(best)
                rings.append(ring)
        outer, holes = [], []
        for ring in rings:
            pts = self.points(ring)
            (outer if signed_area(pts) > 0 else holes).append((ring, pts))
        outer.sort(key=lambda r: abs(signed_area(r[1])))
        out = [[ring] for ring, _ in outer]
        for ring, pts in holes:
            for n, (_, shell) in enumerate(outer):
                a, b = pts[0], pts[1]
                if inside(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), [[shell]]):
                    out[n].append(ring)
                    break
        return out

    @staticmethod
    def _turn(a, b, c):
        ang = math.atan2(c[1] - b[1], c[0] - b[0]) - math.atan2(b[1] - a[1], b[0] - a[0])
        return (ang + math.pi) % (2 * math.pi)


def _thin(points, metres):
    """Douglas-Peucker: the positions of the points worth keeping."""
    keep, todo = {0, len(points) - 1}, [(0, len(points) - 1)]
    while todo:
        a, b = todo.pop()
        (x1, y1), (x2, y2) = points[a], points[b]
        dx, dy = x2 - x1, y2 - y1
        size, worst, at = dx * dx + dy * dy, metres, None
        for n in range(a + 1, b):
            px, py = points[n][0] - x1, points[n][1] - y1
            t = max(0, min(1, (px * dx + py * dy) / size)) if size else 0
            off = math.hypot(px - t * dx, py - t * dy)
            if off > worst:
                worst, at = off, n
        if at is not None:
            keep.add(at)
            todo += [(a, at), (at, b)]
    return sorted(keep)


# ---------- points and labels ----------

def inside(point, polygons):
    x, y = point
    hit = False
    for poly in polygons:
        for ring in poly:
            for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
                if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                    hit = not hit
    return hit


def distance(point, polygons):
    """Distance from a point to the nearest outline."""
    px, py = point
    best = math.inf
    for poly in polygons:
        for ring in poly:
            for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
                dx, dy = x2 - x1, y2 - y1
                t = max(0, min(1, ((px - x1) * dx + (py - y1) * dy) / ((dx * dx + dy * dy) or 1)))
                best = min(best, math.hypot(px - x1 - t * dx, py - y1 - t * dy))
    return best


def label_spot(polygons, rows=48):
    """Best place for a horizontal name: (x, y, clear width), inside the largest polygon."""
    poly = max(polygons, key=lambda p: abs(signed_area(p[0])))
    ys = [y for _, y in poly[0]]
    low, step = min(ys), (max(ys) - min(ys)) / rows
    spans = []
    for n in range(rows):
        y, xs = low + (n + .5) * step, []
        for ring in poly:
            for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
                if (y1 > y) != (y2 > y):
                    xs.append(x1 + (x2 - x1) * (y - y1) / (y2 - y1))
        xs.sort()
        spans.append(list(zip(xs[::2], xs[1::2])))
    best = (0, 0, 0, 0)
    for n, row in enumerate(spans):
        for a, b in row:
            for _ in range(2):  # the name needs some height too: narrow to the rows just above and below
                reach = max(1, round((b - a) * .13 / step))
                for m in range(n - reach, n + reach + 1):
                    near = spans[m] if 0 <= m < rows else []
                    a, b = max(((max(a, c), min(b, d)) for c, d in near), key=lambda s: s[1] - s[0], default=(a, a))
            middle = 1 - .25 * abs(n + .5 - rows / 2) / (rows / 2)  # prefer a central row when widths are close
            best = max(best, ((b - a) * middle, (a + b) / 2, low + (n + .5) * step, b - a))
    return best[1:]
