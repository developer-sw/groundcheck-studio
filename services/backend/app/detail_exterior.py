"""Optional drawing overlay for a review GLB. No changes to the solid body."""

import math
from itertools import pairwise

import numpy as np

from .detail_mesh import require_budget, valid
from .exterior_geometry import DISPLAY_M, curve, flatten
from .height_zones import TRANSFER_EPS_M


def _key(a, b):
    # Resolve only arithmetic noise from composing INSERT and calibration.
    # Near matches within the review tolerance remain separate source paths.
    return tuple(round(value, 9) for value in (*a, *b))


def _datum_edges(review, unavailable):
    index = {}
    for building in review.get("buildings", []):
        if building["base_m"] != 0:
            continue
        for path in building["paths"]:
            for edge in path["edges"]:
                if edge["curved"] or len(edge["points"]) != 2:
                    continue
                key = (building["entity_id"], path["id"], edge["index"])
                if key in unavailable:
                    # The building-local float32 pair vanished. The site frame
                    # can still represent this segment using its own origin.
                    continue
                a, b = edge["points"]
                source = {
                    "entity_id": building["entity_id"],
                    "path_id": path["id"],
                    "edge": edge["index"],
                }
                if math.dist(a, b) > 1e-8:
                    index.setdefault(_key(a, b), {**source, "reversed": False})
                    index.setdefault(_key(b, a), {**source, "reversed": True})
    return index


def add_exterior(doc, evidence, review=None, *, unavailable=()):
    # A single edge pool for the whole placement set. Preserve reversed and
    # shared tile / hatch boundaries by reference rather than double drawing.
    vertices, indices, vertex_ids, segments = [], [], {}, {}
    origin = doc.origin
    existing = _datum_edges(review or {}, unavailable)

    def vertex(pt):
        # Index the decoded glTF representation. Two distinct doubles can
        # map to a single float32, including the endpoints of one line.
        x, y = pt[0] - origin[0], origin[1] - pt[1]
        v = (float(np.float32(x)), 0, float(np.float32(y)))
        valid(math.hypot(v[0] - x, v[2] - y) + DISPLAY_M <= TRANSFER_EPS_M)
        if v not in vertex_ids:
            vertex_ids[v] = len(vertices)
            vertices.append(v)
        return vertex_ids[v]

    def edge(a, b):
        i, j = vertex(a), vertex(b)
        if i == j:
            return None
        if (i, j) in segments:
            return segments[i, j]
        if (j, i) in segments:
            return -segments[j, i]
        require_budget(len(segments) < 500000)
        indices.extend([i, j])
        segments[i, j] = len(segments) + 1
        return segments[i, j]

    def sequence(points):
        return [n for p, q in pairwise(points) if (n := edge(p, q)) is not None]

    def drawing_edge(e):
        if "center" not in e:
            ref = existing.get(_key(e["start"], e["end"]))
            if ref:
                return {**e, "segments": [], "plan_ref": ref}
        points = flatten(e)
        refs = sequence(points)
        item = {**e, "segments": refs}
        if len(refs) < len(points) - 1:
            item["unrendered"] = (
                "coincident"
                if "center" not in e and e["start"] == e["end"]
                else "float32"
            )
            item["collapsed"] = len(points) - 1 - len(refs)
        return item

    def circle(dot):
        x, y = dot["center"]
        p = [x + dot["radius_m"], y]
        return sequence(flatten(curve(p, p, [x, y], math.tau)))

    site = {k: v for k, v in evidence.items() if k not in ("tiles", "paths")}
    # Labels and support associations stay in the model metadata, not a
    # permanent label mesh or a temporary clipping/measurement graphic.
    doc.scene["extras"]["exterior_evidence"] = site
    paths = [
        {
            **row,
            "edges": [drawing_edge(e) for e in row["edges"]],
        }
        for row in evidence["paths"]
    ]
    tiles = [
        {
            **tile,
            "frame_segments": sequence([*tile["corners"], tile["corners"][0]]),
            "dots": [{**d, "segments": circle(d)} for d in tile["dots"]],
        }
        for tile in evidence["tiles"]
    ]
    if not indices:
        doc.scene["extras"]["exterior_references"] = {"paths": paths, "tiles": tiles}
        return
    array = np.asarray(vertices)
    primitive = {
        "mode": 1,
        "attributes": {"POSITION": doc.attribute(array, position=True)},
        "indices": doc.attribute(np.asarray(indices), index=True),
        "material": doc.material("CAD | site evidence", "#b66317"),
    }
    name = "CAD · 외부 평면 근거"
    doc.node(
        name,
        doc.mesh(name, [primitive]),
        [0, 0, 0],
        {
            "kind": "cad_exterior_lines",
            "edition": evidence["edition"],
            "segment_index": "one-based pairs, negative reverses direction",
            "sagitta_m": DISPLAY_M,
            "datum": "relative_0",
            "paths": paths,
            "tiles": tiles,
        },
    )
