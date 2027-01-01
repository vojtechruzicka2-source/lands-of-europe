"""Shapes that the boundary files do not have as such: NUTS regions cut along national lines, and small countries
fitted into the gap that the NUTS map leaves for them. Then their borders are stitched to their neighbours'.

Works on whole numbers: degrees × 10,000, the grid that all packed boundary files are stored on, so a point
read from one file and written back is unchanged.
"""
import math
from collections import defaultdict

import clip
import geometry as geo

SCALE = 10_000
TOLERANCE = 3.5  # a point this close to another shape's border (in grid steps, under 40 m) lies on it
SNAP = 3.5       # points of two shapes this close together are one point
SPECK = 100      # parts and holes of made shapes smaller than this many square grid steps (about 0.01 km²) go


def to_grid(polygons):
    return [[[(round(x * SCALE), round(y * SCALE)) for x, y in ring] for ring in poly] for poly in polygons]


def from_grid(polygons):
    out = []
    for poly in polygons:
        rings = [geo._clean([(round(x / SCALE, geo.GRID), round(y / SCALE, geo.GRID)) for x, y in ring]) for ring in poly]
        if len(rings[0]) > 2:
            out.append([r for r in rings if len(r) > 2])
    return out


def on_grid(polygons):
    """True if every point is on the grid, so the shape can go through the grid and back unchanged."""
    return all(abs(v * SCALE - round(v * SCALE)) < 1e-6 for poly in polygons for ring in poly for p in ring for v in p)


def box(polygons, margin=0):
    xs = [x for poly in polygons for x, _ in poly[0]]
    ys = [y for poly in polygons for _, y in poly[0]]
    return min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin


def meets(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def steps(km, polygons):
    """Grid steps for a distance, measured along the parallel (the shorter way) at the shape's latitude."""
    x0, y0, x1, y1 = box(polygons)
    return km * 1000 / (111_320 * math.cos(math.radians((y0 + y1) / 2 / SCALE))) * SCALE


def fit(shape, land, km):
    """A country that is not in the NUTS map: its outline, widened by `km`, minus the NUTS land around it.

    Where the NUTS map leaves a hole for it (Andorra, San Marino, the Vatican), the result is that hole exactly.
    On a coast the widened part runs into the sea, where the map's water covers it.
    """
    grown = clip.one("inflate", shape, (), steps(km, shape)) if km else shape
    return clip.one("difference", grown, land) if land else grown


def split(region, units):
    """Divide a region among units from another boundary file; slivers between the two go to the nearest unit."""
    return clip.split(region, units)


def tidy(region, parts):
    """Straighten the parts' borders along the region's outline.

    Where a unit's line runs close to the outline, clipping leaves a row of rounded crossing points there, a
    zigzag within a grid step of the true line that the neighbour outside does not share. Points within a grid
    step of the outline are dropped, unless the outline has them too, another part shares them, or the line
    leaves the outline there (where a line between two parts meets it). Changes `parts` in place.
    """
    cell = 64
    segments, corners = defaultdict(list), set()
    for poly in region:
        for ring in poly:
            corners.update(ring)
            for a, b in zip(ring, ring[1:] + ring[:1]):
                for cx in range(min(a[0], b[0]) // cell - 1, max(a[0], b[0]) // cell + 2):
                    for cy in range(min(a[1], b[1]) // cell - 1, max(a[1], b[1]) // cell + 2):
                        segments[(cx, cy)].append((a, b))
    shared = defaultdict(set)
    for n, polygons in enumerate(parts):
        for poly in polygons:
            for ring in poly:
                for p in ring:
                    shared[p].add(n)

    def on_outline(p):
        return any(_near(p, a, b) for a, b in segments.get((p[0] // cell, p[1] // cell), ()))

    for polygons in parts:
        for poly in polygons:
            for ring in poly:
                on = [p not in corners and len(shared[p]) == 1 and on_outline(p) for p in ring]
                # a point where the line leaves the outline stays, even when the other part's is a step away
                ring[:] = [p for i, p in enumerate(ring) if not (on[i] and on[i - 1] and on[(i + 1) % len(ring)])]
        polygons[:] = [[r for r in poly if len(r) > 2] for poly in polygons if len(poly[0]) > 2]


def _near(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    if not length:
        return math.dist(p, a) <= 1
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length
    return -.01 <= t <= 1.01 and abs((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) / math.sqrt(length) <= 1


def snap(shapes, made):
    """Move each point of the `made` shapes onto any point within SNAP of it: first the points of the shapes
    that come from the files unchanged, then those of made shapes handled earlier. Clipping rounds every new
    crossing point to the grid, so two parts that should meet on one point can be a step apart."""
    anchors = defaultdict(list)

    def find(p):
        for cx in (p[0] // 4 - 1, p[0] // 4, p[0] // 4 + 1):
            for cy in (p[1] // 4 - 1, p[1] // 4, p[1] // 4 + 1):
                for q in anchors.get((cx, cy), ()):
                    if (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 <= SNAP * SNAP:
                        return q
        anchors[(p[0] // 4, p[1] // 4)].append(p)
        return p

    for key, polygons in shapes.items():
        if key not in made:
            for poly in polygons:
                for ring in poly:
                    for p in ring:
                        anchors[(p[0] // 4, p[1] // 4)].append(p)
    for key in sorted(made):
        for poly in shapes[key]:
            for ring in poly:
                out = []
                for p in ring:
                    q = find(p)
                    if not out or out[-1] != q:
                        out.append(q)
                ring[:] = out[:-1] if len(out) > 1 and out[0] == out[-1] else out
        shapes[key] = [[r for r in poly if len(r) > 2] for poly in shapes[key] if len(poly[0]) > 2]


def weld(shapes):
    """Insert into every border the points of other shapes that lie on it, so that two neighbours meet on the
    same points, as the shared-border topology needs. Changes `shapes` ({key: polygons on the grid}) in place."""
    cell = 256
    where = defaultdict(set)
    for key, polygons in shapes.items():
        for n, poly in enumerate(polygons):
            for m, ring in enumerate(poly):
                for p in ring:
                    where[(p[0] // cell, p[1] // cell)].add((p, (key, n, m)))
    added = 0
    for key, polygons in shapes.items():
        for n, poly in enumerate(polygons):
            for m, ring in enumerate(poly):
                out = []
                for a, b in zip(ring, ring[1:] + ring[:1]):
                    out.append(a)
                    dx, dy = b[0] - a[0], b[1] - a[1]
                    length = dx * dx + dy * dy
                    if not length:
                        continue
                    found = {}
                    for cx in range((min(a[0], b[0]) - 1) // cell, (max(a[0], b[0]) + 1) // cell + 1):
                        for cy in range((min(a[1], b[1]) - 1) // cell, (max(a[1], b[1]) + 1) // cell + 1):
                            for p, owner in where.get((cx, cy), ()):
                                if owner == (key, n, m) or p == a or p == b:
                                    continue
                                t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length
                                if not 0 < t < 1:
                                    continue
                                if abs((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) / math.sqrt(length) <= TOLERANCE:
                                    found[p] = t
                    for p in sorted(found, key=found.get):
                        out.append(p)
                        added += 1
                ring[:] = out
    return added


def clean(shapes, made):
    """Drop spikes, repeated points and specks from the made shapes."""
    for key in made:
        for poly in shapes[key]:
            for ring in poly:
                ring[:] = geo._clean(ring)  # also removes spikes, where a line runs out and straight back
        shapes[key] = [[r for r in poly if len(r) > 2 and abs(geo.signed_area(r)) > SPECK] for poly in shapes[key]
                       if len(poly[0]) > 2 and abs(geo.signed_area(poly[0])) > SPECK]


def node(shapes, rounds=3):
    """Where two borders cross without a shared point, add the crossing point to both. Returns how many."""
    total = 0
    for _ in range(rounds):
        cell = 64
        segments, index = set(), defaultdict(list)
        for polygons in shapes.values():
            for poly in polygons:
                for ring in poly:
                    for a, b in zip(ring, ring[1:] + ring[:1]):
                        if a != b:
                            segments.add((min(a, b), max(a, b)))
        for seg in segments:
            (x0, y0), (x1, y1) = seg
            for cx in range(min(x0, x1) // cell, max(x0, x1) // cell + 1):
                for cy in range(min(y0, y1) // cell, max(y0, y1) // cell + 1):
                    index[(cx, cy)].append(seg)
        extra, seen = defaultdict(set), set()
        for group in index.values():
            for i, s1 in enumerate(group):
                for s2 in group[i + 1:]:
                    pair = (s1, s2) if s1 < s2 else (s2, s1)
                    if pair in seen:
                        continue
                    seen.add(pair)
                    p = _crossing(*s1, *s2)
                    if p:
                        for seg in (s1, s2):
                            if p not in seg:
                                extra[seg].add(p)
        if not extra:
            break
        total += sum(map(len, extra.values()))
        for polygons in shapes.values():
            for poly in polygons:
                for ring in poly:
                    out = []
                    for a, b in zip(ring, ring[1:] + ring[:1]):
                        out.append(a)
                        more = extra.get((min(a, b), max(a, b)))
                        if more:
                            out.extend(sorted(more, key=lambda p: (p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2))
                    ring[:] = geo._clean(out)
    return total


def _crossing(a, b, c, d):
    """The rounded point where segments ab and cd cross inside both, if they do."""
    r = (b[0] - a[0], b[1] - a[1])
    q = (d[0] - c[0], d[1] - c[1])
    den = r[0] * q[1] - r[1] * q[0]
    if not den or a in (c, d) or b in (c, d):
        return None
    t = ((c[0] - a[0]) * q[1] - (c[1] - a[1]) * q[0]) / den
    u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den
    if 0 < t < 1 and 0 < u < 1:
        return (round(a[0] + t * r[0]), round(a[1] + t * r[1]))
    return None


def faces(shapes, fill=1500):
    """Rebuild a patch of the map from its lines alone: every area enclosed by lines goes to the shape that
    claims most of its outline. So a sliver that two shapes both claim goes to one of them, and a gap (under
    `fill` square grid steps, about 0.1 km²) goes to the neighbour it shares most border with.

    Returns {(a, b): shape} for every border edge, with the shape on the left of a → b (the orientation that
    geometry.Topology uses), and the outlines of the areas that no shape of the patch claims."""
    claims = defaultdict(set)
    links = defaultdict(set)
    for key, polygons in shapes.items():
        for poly in polygons:
            for n, ring in enumerate(poly):
                ring = ring if (geo.signed_area(ring) > 0) == (n == 0) else ring[::-1]  # inside on the left
                for a, b in zip(ring, ring[1:] + ring[:1]):
                    if a != b:
                        claims[(a, b)].add(key)
                        links[a].add(b)
                        links[b].add(a)
    around = {v: sorted(ns, key=lambda w: math.atan2(w[1] - v[1], w[0] - v[0])) for v, ns in links.items()}
    place = {v: {w: i for i, w in enumerate(ns)} for v, ns in around.items()}
    face_of, rings = {}, []
    for start in ((a, b) for a in around for b in around[a]):
        if start in face_of:
            continue
        ring, edge = [], start
        while edge not in face_of:
            face_of[edge] = len(rings)
            ring.append(edge)
            u, v = edge
            ns = around[v]
            edge = (v, ns[(place[v][u] - 1) % len(ns)])  # the next line clockwise: the area stays on the left
        rings.append(ring)
    label = []
    for ring in rings:
        score, length = defaultdict(float), 0
        for a, b in ring:
            length += math.dist(a, b)
            for key in claims.get((a, b), ()):
                score[key] += math.dist(a, b)
        best = max(sorted(score), key=score.get) if score else None
        # An area needs most of its outline claimed. The outside of the patch (negative: its outline runs clockwise)
        # is claimed only around an enclave, by the shape around it, all the way round.
        share = .5 if geo.signed_area([a for a, _ in ring]) > 0 else .9
        label.append(best if best is not None and score[best] >= share * length else None)
    open_gaps = []
    for n, ring in enumerate(rings):
        if label[n] is not None:
            continue
        area = geo.signed_area([a for a, _ in ring])
        if area <= 0:
            continue  # the outside of a patch, or of an island: not a gap
        if area > fill:  # a region outside the patch that it surrounds (Prague), a lake, or a real gap
            open_gaps.append([a for a, _ in ring])
            continue
        score = defaultdict(float)
        for a, b in ring:
            other = label[face_of[(b, a)]]
            if other is not None:
                score[other] += math.dist(a, b)
        if score:
            label[n] = max(sorted(score), key=score.get)
    sides = {edge: label[n] for edge, n in face_of.items() if label[n] is not None}
    return sides, open_gaps
