"""Plan-only detail primitives. Keep all occurrences and their DWG lineage."""

import math
from collections import defaultdict
from itertools import pairwise

import numpy as np
from shapely import constrained_delaunay_triangles, get_coordinates, orient_polygons
from shapely.geometry import Polygon

from .annex_ink import key
from .detail_mesh import require_budget, valid
from .exterior_geometry import DISPLAY_M
from .height_zones import TRANSFER_EPS_M

TINT = {
    "outline": "#643a28",
    "rim": "#83582c",
    "hatch": "#b57844",
    "axis": "#8a6570",
    "open": "#664539",
    "approach": "#495e64",
    "plant": "#266958",
}


def _cap(doc, item, origin):
    shape = Polygon(item["points"])
    triangles = orient_polygons(constrained_delaunay_triangles(shape))
    points = get_coordinates(triangles).reshape(-1, 4, 2)[:, :3].reshape(-1, 2)
    local = points - np.asarray(origin)
    xyz = np.column_stack((local[:, 0], np.zeros(len(points)), -local[:, 1]))
    valid(
        np.linalg.norm(xyz.astype("<f4") - xyz, axis=1).max() + DISPLAY_M
        <= TRANSFER_EPS_M
    )
    return doc.primitive(
        xyz,
        np.arange(len(xyz)).reshape(-1, 3),
        doc.material("Plan | associative hatch face", "#eed1a5"),
        {"kind": "annex_hatch", "id": key(item)},
    )


def add_annex(doc, plan):
    """A common origin, with small local tiles for endpoint precision.

    Ranges address *occurrences*, including equal and reversed pairs. Never
    implicitly connect the end of a polyline to its start. Text is kept as
    text with alignment anchors, not invented strokes or sign locations.
    """
    groups = defaultdict(list)
    for item in plan["items"]:
        if "label" in item:
            continue
        p = item["points"][0]
        tile = tuple(math.floor(v / 4) * 4 + 2 for v in p)
        groups[tile].append(item)
    for origin, items in groups.items():
        primitives = []
        paths = defaultdict(list)
        for item in items:
            if "hatch" in item and item["source"]["closed"] and "area_m2" in item:
                primitives.append(_cap(doc, item, origin))
            paths[item["category"]].append(item)
        for category, group in paths.items():
            vertices, ranges = [], []
            for item in group:
                offset = len(vertices) // 2
                skipped = []
                for index, (a, b) in enumerate(pairwise(item["points"])):
                    if a == b:
                        skipped.append(index)
                    else:
                        vertices.extend([a, b])
                count = len(vertices) // 2 - offset
                strokes = item.get("hatch", {}).get("strokes", [])
                for a, b in strokes:
                    vertices.extend([a, b])
                ranges.append(
                    {
                        "id": key(item),
                        "start": offset,
                        "count": count,
                        "pattern": len(strokes),
                        "zero_chords": skipped,
                    }
                )
            if not vertices:
                continue
            require_budget(len(vertices) <= 500000)
            xy = np.asarray(vertices) - np.asarray(origin)
            xyz = np.column_stack((xy[:, 0], np.zeros(len(xy)), -xy[:, 1]))
            stored = xyz.astype("<f4")
            valid(
                np.linalg.norm(stored - xyz, axis=1).max() + DISPLAY_M <= TRANSFER_EPS_M
            )
            valid((stored[::2] != stored[1::2]).any(axis=1).all())
            primitives.append(
                {
                    "mode": 1,
                    "attributes": {"POSITION": doc.attribute(stored, position=True)},
                    "indices": doc.attribute(np.arange(len(vertices)), index=True),
                    "material": doc.material(
                        "Plan | " + category, TINT.get(category, "#374451")
                    ),
                    "extras": {
                        "kind": "annex_lines",
                        "category": category,
                        "segments": ranges,
                    },
                }
            )
        if primitives:
            doc.node(
                "Annex plan",
                doc.mesh("Placed CAD paths", primitives),
                doc.position(origin),
                {"kind": "annex", "datum": "relative_ground"},
            )
    doc.scene["extras"]["site"]["annex"] = {
        **plan,
        "interpretation": "Plan evidence only. Text anchors are metadata. No proven height, quantity, door width or assigned use. No display elevation applied.",
    }
