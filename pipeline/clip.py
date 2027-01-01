"""Python side of pipeline/clip.cpp: union, intersection, difference and inflation of polygons.

Polygons are lists of rings of (x, y) integer pairs, outer ring first. The C++ tool is compiled on first use
(g++ is needed once; the binary is kept in pipeline/.bin, which is not in the repository).
"""
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE / ".bin" / "clip"
SOURCES = [HERE / "clip.cpp", *sorted((HERE / "vendor/clipper2/src").glob("*.cpp"))]


def _tool():
    newest = max(p.stat().st_mtime for p in SOURCES)
    if not TOOL.exists() or TOOL.stat().st_mtime < newest:
        TOOL.parent.mkdir(exist_ok=True)
        subprocess.run(["g++", "-O2", "-std=c++17", "-I", str(HERE / "vendor/clipper2/include"), *map(str, SOURCES),
                        "-o", str(TOOL)], check=True)
    return TOOL


def _paths(polygons):
    rings = [ring for poly in polygons for ring in poly if len(ring) > 2]
    return f"{len(rings)}\n" + "".join(f"{len(r)} " + " ".join(f"{x} {y}" for x, y in r) + "\n" for r in rings)


def _call(text):
    return subprocess.run([str(_tool())], input=text, capture_output=True, text=True, check=True).stdout.split("\n")


def _result(out, i):
    count, i, polys = int(out[i].split()[1]), i + 1, []
    for _ in range(count):
        rings, i = int(out[i].split()[1]), i + 1
        poly = []
        for _ in range(rings):
            v = list(map(int, out[i].split()[1:]))
            poly.append(list(zip(v[::2], v[1::2])))
            i += 1
        polys.append(poly)
    return polys, i


def run(jobs):
    """jobs: [(op, A, B, delta)]; returns one list of polygons per job."""
    out = _call("".join(f"OP {op} {delta}\nA {_paths(a)}B {_paths(b)}GO\n" for op, a, b, delta in jobs))
    results, i = [], 0
    while i < len(out) and out[i]:
        polys, i = _result(out, i)
        results.append(polys)
    return results


def split(region, units, step=32):
    """Divide `region` among `units` (a list of polygon lists). Returns (one polygon list per unit, area left)."""
    out = _call(f"OP split {step}\nA {_paths(region)}U {len(units)}\n" + "".join(f"B {_paths(u)}" for u in units) + "GO\n")
    head = out[0].split()
    pieces, i = [], 1
    for _ in range(int(head[1])):
        polys, i = _result(out, i)
        pieces.append(polys)
    return pieces, float(head[2])


def one(op, a, b=(), delta=0):
    return run([(op, a, list(b), delta)])[0]
