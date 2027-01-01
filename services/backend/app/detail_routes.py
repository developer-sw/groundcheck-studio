"""Record the actual draw range of each non-duplicated plan run in a detailed GLB.

The existing exterior overlay may already carry a source on the same datum.
Intersect signed analytical intervals before discretising. The comparison
closure is metadata only. It must not become a second parcel or roadway.
"""

import math
from collections import defaultdict
from itertools import pairwise

import numpy as np
import shapely as sh

from .detail_mesh import require_budget, valid
from .exterior_geometry import flatten, length, overlaps
from .height_zones import TRANSFER_EPS_M
from .route_ink import _extent
from .street_ink import CHORD, JOIN, Source, Span

_COLORS = {
    "road": "#68563f",
    "border": "#31817b",
    "paving": "#92704b",
    "plot": "#836b56",
    "marking": "#a49b86",
    "grid": "#857969",
    "plan": "#635e52",
    "placed": "#7f796a",
}


class ExteriorIndex:
    def __init__(self, exterior):
        self.links = []
        self.edges = [
            (p["id"], j, e)
            for p in (exterior or {}).get("paths", [])
            if p.get("role") == "base"
            for j, e in enumerate(p["edges"])
            if "major" not in e and length(e) > JOIN
        ]
        self.tree = sh.STRtree([_extent(e) for _, _, e in self.edges])
        self.checks = 0

    def pieces(self, path, slot, edges, run):
        if run.get("shared"):
            return []
        if not edges or "major" in edges[run["edge"]] or not self.edges:
            return [run["points"]]
        e = Source(path, run["edge"], edges[run["edge"]])
        curve = Span(e, run["t0"], run["t1"]).geometry()
        x, y, s, t = _extent(curve).bounds
        near = self.tree.query(sh.box(x - JOIN, y - JOIN, s + JOIN, t + JOIN))
        self.checks += len(near)
        require_budget(self.checks < 4000000)
        matches = []
        for k in sorted(near):
            name, j, prior = self.edges[k]
            for f in overlaps(curve, prior):
                if f["offset_m"] <= JOIN:
                    matches.append((f["start"], f["stop"], name, j))
        if not matches:
            return [run["points"]]
        cuts = sorted({0.0, 1.0, *(v for lo, hi, _, _ in matches for v in (lo, hi))})
        result = []
        for lo, hi in pairwise(cuts):
            if (hi - lo) * length(curve) <= JOIN:
                continue
            ref = next(((n, j) for a, b, n, j in matches if a <= lo and hi <= b), None)
            if ref:
                self.links.append(
                    {
                        "id": "base/" + path,
                        "slot": slot,
                        "from": lo,
                        "to": hi,
                        "exterior": ref[0],
                        "edge": ref[1],
                    }
                )
            else:
                partial = Span(Source(path, e.index, curve), lo, hi).geometry()
                result.append(flatten(partial, CHORD))
        return result


def _issue(doc, role, batch):
    vertices = []
    ranges = []
    for h, slot, path in batch:
        start = len(vertices)
        for p, q in pairwise(path):
            if p != q:
                vertices.extend([p, q])
        if len(vertices) > start:
            ranges.append(
                {
                    "id": "base/" + h,
                    "slot": slot,
                    "first": start,
                    "count": len(vertices) - start,
                }
            )
    if not vertices:
        return
    pts = np.asarray(vertices)
    origin = (pts.min(0) + pts.max(0)) / 2
    exact = pts - origin
    xy = exact.astype("<f4")
    valid(np.linalg.norm(exact - xy, axis=1).max() + CHORD <= TRANSFER_EPS_M)
    # Filter only pairs collapsed by Float32. Keep their exact endpoints
    # and their positions in the run in the inspection record.
    changed = (xy[0::2] != xy[1::2]).any(axis=1)
    if not changed.all():
        out = 0
        for r in ranges:
            j = r["first"] // 2
            tags = np.where(~changed[j : j + r["count"] // 2])[0]
            if len(tags):
                for n in tags:
                    valid(
                        math.dist(pts[2 * (j + n)], pts[2 * (j + n) + 1])
                        <= TRANSFER_EPS_M
                    )
                r["collapsed"] = tags.tolist()
                r["count"] -= 2 * len(tags)
            r["first"] = out
            out += r["count"]
        xy = xy[np.repeat(changed, 2)]
    if not len(xy):
        return
    p = np.column_stack((xy[:, 0], np.zeros(len(xy)), -xy[:, 1]))
    primitive = {
        "mode": 1,
        "attributes": {"POSITION": doc.attribute(p, position=True)},
        "indices": doc.attribute(np.arange(len(p)), index=True),
        "material": doc.material("Route ink | " + role, _COLORS[role]),
        "extras": {"kind": "route_ink", "runs": ranges},
    }
    name = "CAD · " + role
    doc.node(
        name,
        doc.mesh(name, [primitive]),
        doc.position(origin),
        {
            "kind": "route_ink",
            "role": role,
            "datum": "relative_ground",
            "height_m": None,
            "quantity": None,
        },
    )


def issue(doc, plan, index):
    groups = defaultdict(list)
    for p in plan["paths"]:
        for slot, r in enumerate(p["runs"]):
            for piece in index.pieces(p["path"], slot, p["source"]["edges"], r):
                # A short nonzero line can disappear in a large batch even
                # within the transfer tolerance. Use a finer local origin
                # for those runs so they remain individually addressable.
                tiny = len(piece) == 2 and math.dist(*piece) < TRANSFER_EPS_M
                size = 0.001 if tiny else 64
                groups[
                    p["role"], size, *(math.floor(v / size) for v in piece[0])
                ].append((p["path"], slot, piece))
    require_budget(len(groups) <= 4096)
    for (role, *_), batch in groups.items():
        _issue(doc, role, batch)
    doc.scene["extras"]["site"]["exterior_run_refs"] = index.links
