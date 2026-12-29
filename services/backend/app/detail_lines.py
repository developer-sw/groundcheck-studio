"""Optional CAD datum lines. No wall, highlighting or temporary section meshes."""

from itertools import pairwise

import numpy as np

from .detail_mesh import valid
from .height_zones import TRANSFER_EPS_M


def _placed(doc, entity, item):
    x, y = entity["geometry"]["rings"][0][0]
    vertices, indices, ids, segments = [], [], {}, {}

    def vertex(p):
        point = (p[0] - x, 0, y - p[1])
        if point not in ids:
            ids[point] = len(vertices)
            vertices.append(point)
        return ids[point]

    def line(a, b):
        # Signed one-based segment numbers preserve original order when two
        # paths share a reversed edge. No rounding or stitching across paths.
        i, j = vertex(a), vertex(b)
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
            edges.append(
                {
                    **{k: v for k, v in edge.items() if k != "points"},
                    "segments": [line(a, b) for a, b in pairwise(edge["points"])],
                }
            )
        records.append({**path, "edges": edges})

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
    for item in review["buildings"]:
        if item["paths"]:
            _placed(doc, buildings[item["entity_id"]], item)
        else:
            evidence["building_line_holds"].append(item)
