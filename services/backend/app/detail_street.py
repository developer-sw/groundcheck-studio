"""Issue registered street plan meshes without the viewport-only depth bias."""

from itertools import pairwise

import numpy as np

from .detail_mesh import valid
from .height_zones import TRANSFER_EPS_M
from .street_ink import CHORD


def _local(points, origin):
    x, y = origin
    data = np.array([[p[0] - x, 0.0, y - p[1]] for p in points])
    valid(
        np.linalg.norm(data.astype("<f4") - data, axis=1).max() + CHORD
        <= TRANSFER_EPS_M
    )
    return data


def _face(doc, part, origin, material, tag):
    data = _local([p for edge in part["edges"] for p in edge["points"][:-1]], origin)
    indices = np.array(part["triangles"])
    a, b, c = (data[col] for col in indices.T)
    reverse = np.cross(b - a, c - a)[:, 1] < 0
    indices[reverse] = indices[reverse, ::-1]
    return doc.primitive(data, indices, material, {**tag, "kind": "street_face"})


def _outline(doc, part, origin, material, tag, seen, shared):
    # Two adjoining bays have the same rib in opposite directions. Keep
    # both references in the evidence and issue that stroke only once.
    vertices = []
    ledger = []
    for role in ("edges", "braces"):
        for slot, segment in enumerate(part[role]):
            if segment["handle"] in shared:
                continue
            a, b = sorted((segment["t0"], segment["t1"]))
            key = (segment["handle"], segment["edge"], a, b)
            if key in seen:
                continue
            seen.add(key)
            first = len(vertices)
            for u, v in pairwise(segment["points"]):
                vertices.extend([u, v])
            ledger.append(
                {
                    "role": role,
                    "slot": slot,
                    "first": first,
                    "count": len(vertices) - first,
                }
            )
    if vertices:
        data = _local(vertices, origin).astype("<f4")
        valid((data[::2] != data[1::2]).any(axis=1).all())
        return {
            "mode": 1,
            "attributes": {"POSITION": doc.attribute(data, position=True)},
            "indices": doc.attribute(np.arange(len(data)), index=True),
            "material": material,
            "extras": {**tag, "kind": "street_lines", "runs": ledger},
        }


def add_street(doc, plan, paint, shared=frozenset()):
    for feature in plan["features"]:
        path = feature["path"]
        wall = feature["kind"] == "seat_wall"
        origin = feature["annotation"]["tip"]
        primitives = []
        seen = set()
        fill = paint(
            doc,
            "Seat surface" if wall else "Radial bay",
            "#dcad79" if wall else "#86cbd0",
            opacity=0.78,
        )
        ink = paint(
            doc, "Seat ink" if wall else "Radial ink", "#62341b" if wall else "#124758"
        )
        for i, part in enumerate(feature["parts"]):
            tag = {"path": path, "part": i, "plan_only": True}
            tag["shared_ink"] = [
                {"role": role, "slot": slot, "target": "base/" + span["handle"]}
                for role in ("edges", "braces")
                for slot, span in enumerate(part[role])
                if span["handle"] in shared
            ]
            primitives.append(_face(doc, part, origin, fill, tag))
            lines = _outline(doc, part, origin, ink, tag, seen, shared)
            if lines:
                primitives.append(lines)
        doc.node(
            "Registered plan | " + path,
            doc.mesh("Leader and original spans", primitives),
            doc.position(origin),
            {
                "kind": "street",
                "site_id": "facility/" + path,
                "path": path,
                "drawing": "facility",
                "fixture_kind": feature["kind"],
                "height_m": None,
                "datum": "relative_ground",
                "shape_state": "plan_evidence",
            },
        )
