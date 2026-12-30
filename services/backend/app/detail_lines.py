"""Optional CAD datum lines. No wall, highlighting or temporary section meshes."""

import math
from itertools import pairwise

import numpy as np

from .detail_mesh import valid
from .height_zones import TRANSFER_EPS_M

PLAN_ENCODING = "cad-plan-f32-v1"


def _placed(doc, entity, item, compact, unavailable):
    x, y = entity["geometry"]["rings"][0][0]
    vertices, indices, ids, segments = [], [], {}, {}

    def vertex(p):
        point = (p[0] - x, 0, y - p[1])
        if compact:
            # Index the exact triplet the viewer will decode. Test every
            # original coordinate before sharing the encoded endpoint.
            data = (float(np.float32(point[0])), 0, float(np.float32(point[2])))
            valid(math.dist(data, point) <= TRANSFER_EPS_M)
            point = data
        if point not in ids:
            ids[point] = len(vertices)
            vertices.append(point)
        return ids[point]

    def line(a, b):
        # Signed one-based segment numbers preserve original order when two
        # paths share a reversed edge. No rounding or stitching across paths.
        i, j = vertex(a), vertex(b)
        if compact and i == j:
            return None
        if (i, j) in segments:
            return segments[i, j]
        if (j, i) in segments:
            return -segments[j, i]
        indices.extend((i, j))
        segments[i, j] = len(segments) + 1
        return segments[i, j]

    records = []
    for path in item["paths"]:
        edges = []
        for edge in path["edges"]:
            row = {k: v for k, v in edge.items() if k != "points"}
            refs, omitted = [], []
            for pair, (a, b) in enumerate(pairwise(edge["points"])):
                ref = line(a, b)
                if ref is None:
                    reason = "coincident" if a == b else "float32"
                    omitted.append({"pair": pair, "reason": reason})
                else:
                    refs.append(ref)
            row["segments"] = refs
            if omitted:
                # Keep the input samples in world metres, including positions
                # within a curve. Empty segments do not mean a missing source.
                row.update(omitted=omitted, source_points_m=edge["points"])
                unavailable.add((item["entity_id"], path["id"], edge["index"]))
            edges.append(row)
        records.append({**path, "edges": edges})

    if compact and not indices:
        doc.scene["extras"]["building_line_holds"].append(
            {**item, "paths": records, "reason": "no_drawable_pairs"}
        )
        return

    array = np.asarray(vertices)
    valid(np.max(np.linalg.norm(array.astype("<f4") - array, axis=1)) <= TRANSFER_EPS_M)
    primitive = {
        "mode": 1,  # glTF LINES, never LINE_LOOP
        "attributes": {"POSITION": doc.attribute(array, position=True)},
        "indices": doc.attribute(np.asarray(indices), index=True),
        "material": doc.material("CAD | reference plane", "#176b82"),
    }
    name = entity["label"] + " · CAD 원선"
    doc.node(
        name,
        doc.mesh(name, [primitive]),
        doc.position([x, y], item["base_m"]),
        {
            "kind": "cad_plan_lines",
            "segment_index": "one-based pairs, negative reverses direction",
            **item,
            "paths": records,
        },
    )


def add_lines(doc, buildings, review):
    evidence = doc.scene["extras"]
    evidence["display_assumptions"].append(
        "CAD plan lines are on the building datum only. A wall link describes a plan "
        "overlap with the adopted shell, not evidence of a vertical opening or finish."
    )
    evidence["building_line_holds"] = []
    manifest = evidence.get("detail_manifest", {})
    compact = manifest.get("plan_encoding") == PLAN_ENCODING
    unavailable = set()
    for item in review["buildings"]:
        if item["paths"]:
            _placed(doc, buildings[item["entity_id"]], item, compact, unavailable)
        else:
            evidence["building_line_holds"].append(item)
    return unavailable
