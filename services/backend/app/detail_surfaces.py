"""Cut a common datum into addressable surface patches instead of stacking caps."""

from itertools import pairwise

import numpy as np
import shapely as sh

from .detail_annex import _paint
from .detail_mesh import valid
from .height_zones import TRANSFER_EPS_M
from .site_regions import coordinates
from .street_ink import CHORD


def _grid(points, origin):
    local = np.asarray(points) - origin
    xy = local.astype("<f4").astype(np.float64)
    valid(np.linalg.norm(local - xy, axis=1).max() + CHORD <= TRANSFER_EPS_M)
    return xy


def cut(outline, faces, origin):
    """Use one Float32 lattice on both sides of every ground joint."""

    def shape(area):
        pieces = []
        for poly in area["polygons"]:
            rings = [_grid(r, origin) for r in poly]
            s = sh.Polygon(rings[0], rings[1:])
            valid(s.is_valid and s.area > 0)
            pieces.append(s)
        return sh.union_all(pieces)

    filled = sh.union_all([shape(f) for f in faces])
    remainder = shape(outline).difference(filled)
    if remainder.is_empty:
        return []
    return [
        [(np.asarray(r) + origin).tolist() for r in p] for p in coordinates(remainder)
    ]


def _strokes(doc, lines, origin, category, color, slots=None):
    points, spans = [], []
    for i, line in enumerate(lines):
        if not line:
            continue
        start = len(points)
        for p, q in pairwise(line):
            points.extend((p, q))
        spans.append(
            {
                "slot": i if slots is None else slots[i],
                "first": start,
                "count": len(points) - start,
            }
        )
    if not points:
        return []
    xy = _grid(points, origin)
    valid((xy[0::2] != xy[1::2]).any(axis=1).all())
    p = np.column_stack((xy[:, 0], np.zeros(len(xy)), -xy[:, 1]))
    return [
        {
            "mode": 1,
            "attributes": {"POSITION": doc.attribute(p, position=True)},
            "indices": doc.attribute(np.arange(len(p)), index=True),
            "material": _paint(doc, category, color),
            "extras": {"kind": category, "runs": spans},
        }
    ]


def lines(doc, face, origin):
    slots, outlines = [], []
    coverage = face.get("_coverage")
    for j, run in enumerate(face["outlines"]):
        if "shared" in run:
            continue
        rings = face["rings"][run["loop"]]["edges"]
        for piece in (
            coverage.pieces(face["path"], j, rings, run)
            if coverage
            else [run["points"]]
        ):
            slots.append(j)
            outlines.append(piece)
    return _strokes(
        doc,
        outlines,
        origin,
        "shoreline" if face["kind"] == "water" else "paving_edge",
        "#22646d" if face["kind"] == "water" else "#735f49",
        slots,
    ) + _strokes(doc, face["strokes"], origin, "hatch_pattern", "#ad916e")


def issue(doc, plan, origin, cap, coverage=None):
    for f in plan["faces"]:
        points = np.asarray([p for poly in f["polygons"] for p in poly[0]])
        local = origin if origin is not None else (points.min(0) + points.max(0)) / 2
        water = f["kind"] == "water"
        material = doc.material(
            "Water plan" if water else "Paving plan",
            "#60b6ba" if water else "#dfc9a9",
            roughness=0.42 if water else 0.9,
        )
        label = "수경" if water else "포장"
        area = {**f, "label": label, "drawing": "base", "_coverage": coverage}
        cap(doc, area, material, None, 0, origin=local, surface=True)


def fixture_ink(doc, layers):
    """Retain existing symbol strokes over cutouts without issuing another fixture."""
    ids = set((layers.get("annex") or {}).get("surfaces", {}).get("fixture_paths", []))
    for f in layers.get("fixtures", []):
        if f["path"] not in ids:
            continue
        xy = np.asarray(f["xy"])
        lines = []
        for line in f["lines"]:
            local = _grid(line, xy) if line else []
            lines.append(
                [
                    p
                    for j, p in enumerate(line)
                    if not j or not np.array_equal(local[j], local[j - 1])
                ]
            )
        parts = _strokes(
            doc,
            lines,
            xy,
            "fixture_preview",
            "#fff9eb" if f["kind"] == "parking" else "#6e5239",
        )
        if parts:
            name = f["label"] + " · 기호 " + f["path"]
            doc.node(
                name,
                doc.mesh(name, parts),
                doc.position(xy),
                {
                    "kind": "fixture_preview",
                    "owner": "base/" + f["path"],
                    "datum": "relative_ground",
                    "quantity": None,
                    "geometry_state": "existing_symbol_strokes",
                },
            )
