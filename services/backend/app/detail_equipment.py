"""Issue source strokes independently of furniture assumptions and layer masks."""

from collections import defaultdict

import numpy as np

from .detail_mesh import valid
from .equipment_curves import TOLERANCE_M
from .height_zones import TRANSFER_EPS_M
from .site_equipment import instances

COLORS = {
    "play": "#70301e",
    "exercise": "#184e60",
    "safety": "#bf401c",
    "axis": "#765f9f",
    "dimension": "#376483",
    "hatch": "#876845",
}


def _index(plan):
    """Node + batch + vertex offset identify one occurrence, down to its subpaths.

    Do not serialize the full base64 geometry a second time. Coordinates for
    point labels stay with the label (there is no implied physical plate).
    """
    index = []
    for block in plan["definitions"]:
        batches = []
        for batch in block["batches"]:
            if batch["role"] == "label":
                batches.append(batch)
            else:
                batches.append({k: v for k, v in batch.items() if k != "vertices"})
        index.append({**block, "batches": batches})
    return {**plan, "definitions": index}


def _fills(doc, frame, batch, xyz, center, extras):
    """Hatch triangles and dashes address the same occurrence as its outline."""
    m = np.asarray(frame["transform"]).reshape(3, 4)
    ox, oy = center
    material = doc.material("Equipment | pattern", COLORS["hatch"])
    doc.doc["materials"][material]["alphaMode"] = "BLEND"
    first = 0
    for handle, count in zip(batch["handles"], batch["counts"], strict=True):
        record = extras[handle]
        tag = {"path": frame["path"] + "/" + handle, "plan_only": True}
        segment = xyz[first : first + count]
        first += count
        if record.get("faces"):
            local = np.column_stack(
                (segment[:, 0] - ox, segment[:, 2], oy - segment[:, 1])
            )
            faces = np.array(record["faces"])
            # A planar reflection may reverse a winding.
            a, b, c = (local[idx] for idx in faces.T)
            reversed_face = np.cross(b - a, c - a)[:, 1] < 0
            faces[reversed_face] = faces[reversed_face, ::-1]
            yield doc.primitive(
                local, faces, material, {**tag, "kind": "equipment_hatch"}
            )
        if record.get("strokes"):
            raw = np.asarray(record["strokes"]).reshape(-1, 3)
            ink = raw @ m[:, :3].T + m[:, 3]
            local = np.column_stack((ink[:, 0] - ox, ink[:, 2], oy - ink[:, 1]))
            stored = local.astype("<f4")
            valid(
                np.linalg.norm(local - stored, axis=1).max() + TOLERANCE_M
                <= TRANSFER_EPS_M
            )
            valid((stored[::2] != stored[1::2]).any(axis=1).all())
            yield {
                "mode": 1,
                "material": material,
                "attributes": {"POSITION": doc.attribute(stored, position=True)},
                "indices": doc.attribute(np.arange(len(ink)), index=True),
                "extras": {**tag, "kind": "equipment_pattern"},
            }


def add_equipment(doc, plan):
    # Retain the node hierarchy of the site rather than the many thousands
    # of original entities. Vertices per frame are already in world metres.
    grouped = defaultdict(list)
    lookup = {}
    for block in plan["definitions"]:
        parts = {r["handle"]: r for r in block["records"]}
        for index, b in enumerate(block["batches"]):
            lookup[id(b)] = (index, parts)
    for unit, frame, batch, xyz in instances(plan):
        role = batch["role"]
        if role == "label":
            continue
        x, y, a, b = unit["bounds"]
        center = ((x + a) * 0.5, (y + b) * 0.5)
        index, parts = lookup[id(batch)]
        if batch["kind"] == "HATCH":
            grouped[unit["path"]].extend(_fills(doc, frame, batch, xyz, center, parts))
        counts = []
        for handle, n in zip(batch["handles"], batch["counts"], strict=True):
            lengths = parts.get(handle, {}).get("parts", [n])
            valid(sum(lengths) == n and min(lengths) > 0)
            counts.extend(lengths)
        local = np.column_stack(
            (xyz[:, 0] - center[0], xyz[:, 2], center[1] - xyz[:, 1])
        )
        stored = local.astype("<f4")
        valid(
            np.linalg.norm(local - stored, axis=1).max() + TOLERANCE_M <= TRANSFER_EPS_M
        )

        # Drop only zero chords. Never connect successive paths or rings.
        start = np.delete(np.arange(len(xyz)), np.cumsum(counts) - 1)
        nonzero = (local[start] != local[start + 1]).any(axis=1)
        zero = start[~nonzero].tolist()
        start = start[nonzero]
        if not len(start):
            continue
        valid((stored[start] != stored[start + 1]).any(axis=1).all())
        tint = unit["kind"] if role == "body" else role
        material = doc.material("Equipment | " + tint, COLORS[tint])
        doc.doc["materials"][material]["alphaMode"] = "BLEND"
        grouped[unit["path"]].append(
            {
                "mode": 1,
                "material": material,
                "attributes": {"POSITION": doc.attribute(stored, position=True)},
                "indices": doc.attribute(
                    np.column_stack((start, start + 1)).ravel(), index=True
                ),
                "extras": {
                    "kind": "equipment_lines",
                    "role": role,
                    "path": frame["path"],
                    "batch": index,
                    "zero_chords": zero,
                },
            }
        )

    for unit in plan["units"]:
        key = unit["path"]
        if key not in grouped:
            continue
        x, y, a, b = unit["bounds"]
        doc.node(
            "Plan | " + key,
            doc.mesh("Registered equipment", grouped[key]),
            doc.position(((x + a) * 0.5, (y + b) * 0.5)),
            {
                "kind": "equipment",
                "site_id": "base/" + key,
                "drawing": "base",
                "path": key,
                "fixture_kind": unit["kind"],
                "datum": "drawing_z",
                "height_m": None,
                "shape_state": "plan_evidence",
            },
        )
    return _index(plan)
