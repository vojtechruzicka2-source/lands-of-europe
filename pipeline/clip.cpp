// Polygon operations for the build, using the Clipper2 library (pipeline/vendor/clipper2).
//
// Reads jobs from stdin, writes results to stdout. Coordinates are integers.
//   job:    OP <union|intersect|difference|inflate> <delta>\n  A <n>\n <n paths>  B <m>\n <m paths>  GO\n
//   path:   <k> x1 y1 ... xk yk\n
//   result: RESULT <p>\n then per polygon: POLY <r>\n then r paths (outer ring first, then its holes)
//   split:  OP split <largest step>\n  A <region>  U <n>\n  then n times B <paths>  GO\n
//           Divides the region among n units: each gets the part of the region it covers, then the leftover
//           (slivers where the unit files and the region outline differ, lakes) goes to the nearest unit, by
//           growing the units in steps of 4, 8, 16... up to <largest step>.
//           Writes SPLIT <n> <leftover area>\n then one result per unit.
// Rings keep collinear points, so borders shared with untouched neighbours keep every vertex.
#include "clipper2/clipper.h"
#include <iostream>
#include <string>

using namespace Clipper2Lib;

static Paths64 readPaths(std::istream& in) {
  std::string tag; size_t n; in >> tag >> n;
  Paths64 out(n);
  for (auto& p : out) {
    size_t k; in >> k; p.resize(k);
    for (auto& pt : p) in >> pt.x >> pt.y;
  }
  return out;
}

static void writeRing(const Path64& p) {
  std::cout << p.size();
  for (const auto& pt : p) std::cout << ' ' << pt.x << ' ' << pt.y;
  std::cout << '\n';
}

static void collect(const PolyPath64& node, std::vector<std::vector<const Path64*>>& polys) {
  for (const auto& outer : node) {  // children of the root, or of a hole, are outer rings
    std::vector<const Path64*> rings{&outer->Polygon()};
    for (const auto& hole : *outer) rings.push_back(&hole->Polygon());
    polys.push_back(rings);
    for (const auto& hole : *outer) collect(*hole, polys);
  }
}

static void writeResult(const Paths64& paths) {
  Clipper64 c;
  c.PreserveCollinear(true);
  c.AddSubject(paths);
  PolyTree64 tree;
  c.Execute(ClipType::Union, FillRule::NonZero, tree);
  std::vector<std::vector<const Path64*>> polys;
  collect(tree, polys);
  std::cout << "RESULT " << polys.size() << '\n';
  for (const auto& rings : polys) {
    std::cout << "POLY " << rings.size() << '\n';
    for (const auto* r : rings) writeRing(*r);
  }
}

static Paths64 apply(ClipType t, const Paths64& a, const Paths64& b) {
  Clipper64 c;
  c.PreserveCollinear(true);
  c.AddSubject(a);
  if (!b.empty()) c.AddClip(b);
  Paths64 out;
  c.Execute(t, FillRule::NonZero, out);
  return out;
}

static void split(const Paths64& region, std::vector<Paths64>& units, double step, double limit) {
  Paths64 taken;
  for (auto& u : units) {  // each unit's part of the region, never land an earlier unit already has
    u = apply(ClipType::Difference, apply(ClipType::Intersection, region, u), taken);
    taken.insert(taken.end(), u.begin(), u.end());
  }
  Paths64 left = apply(ClipType::Difference, region, taken);
  // Small, equal steps after the first few, so no unit runs far ahead of its neighbours into a wide leftover such
  // as a lake; the order of the units alternates each round for the same reason.
  for (int round = 0; !left.empty() && round < 2000; ++round, step = std::min(step * 2, limit)) {
    Rect64 box = GetBounds(left);
    bool grew = false;
    for (size_t k = 0; k < units.size(); ++k) {
      auto& u = units[round % 2 ? units.size() - 1 - k : k];
      if (u.empty() || left.empty()) continue;
      Rect64 near = GetBounds(u);
      if (near.left - step > box.right || near.right + step < box.left ||
          near.top - step > box.bottom || near.bottom + step < box.top) continue;
      Paths64 grow = apply(ClipType::Intersection,
                           InflatePaths(u, step, JoinType::Round, EndType::Polygon, 2.0, step / 20 + 1), left);
      if (grow.empty()) continue;
      Paths64 both = u;
      both.insert(both.end(), grow.begin(), grow.end());
      u = apply(ClipType::Union, both, {});
      left = apply(ClipType::Difference, left, grow);
      grew = true;
    }
    if (!grew && step == limit) break;  // what is left touches no unit: specks from rounding
  }
  double rest = 0;
  for (const auto& p : left) rest += std::abs(Area(p));
  // The claims above were made one clipping at a time, so neighbours can overlap or miss each other by a
  // rounding step. Cut the final parts in turn instead: each takes its claim, widened by two grid steps to close
  // such gaps, minus the parts already cut. Two parts then meet on the same points.
  Paths64 cut;
  for (auto& u : units) {
    if (u.empty()) continue;
    Paths64 claim = InflatePaths(u, 2, JoinType::Miter, EndType::Polygon, 2.0);
    u = apply(ClipType::Difference, apply(ClipType::Intersection, region, claim), cut);
    cut.insert(cut.end(), u.begin(), u.end());
  }
  std::cout << "SPLIT " << units.size() << ' ' << rest << '\n';
  for (const auto& u : units) writeResult(u);
}

int main() {
  std::ios::sync_with_stdio(false);
  std::string tag, op; double delta;
  while (std::cin >> tag >> op >> delta) {
    Paths64 a = readPaths(std::cin);
    if (op == "split") {
      size_t n; std::cin >> tag >> n;
      std::vector<Paths64> units(n);
      for (auto& u : units) u = readPaths(std::cin);
      std::cin >> tag;  // GO
      split(a, units, 4, delta);
      std::cout.flush();
      continue;
    }
    Paths64 b = readPaths(std::cin);
    std::cin >> tag;  // GO
    Clipper64 c;
    c.PreserveCollinear(true);
    PolyTree64 tree;
    if (op == "inflate") {
      a = InflatePaths(a, delta, JoinType::Round, EndType::Polygon, 2.0, delta / 20 + 1);
      op = "union";
    }
    c.AddSubject(a);
    if (!b.empty()) c.AddClip(b);
    ClipType t = op == "intersect" ? ClipType::Intersection
               : op == "difference" ? ClipType::Difference : ClipType::Union;
    c.Execute(t, FillRule::NonZero, tree);
    std::vector<std::vector<const Path64*>> polys;
    collect(tree, polys);
    std::cout << "RESULT " << polys.size() << '\n';
    for (const auto& rings : polys) {
      std::cout << "POLY " << rings.size() << '\n';
      for (const auto* r : rings) writeRing(*r);
    }
    std::cout.flush();
  }
}
