"""Read the transformed plan, then describe a clearly hypothetical elevation.

A symbol's axis-aligned extents are useful for culling. They do not describe
the axes of the object, even for a square. Work on complete placed strokes.
"""

import math

from shapely import Point, Polygon

EDITION = "symbol-roof/1"
# Metres. Reject skew rather than constructing a replacement bounding box.
_EPS = 1e-7


def _straight(entity):
    if entity is None:
        return False
    if entity.dxftype() == "LWPOLYLINE":
        return not entity.has_arc
    return (
        entity.dxftype() == "POLYLINE"
        and not entity.dxf.flags & (2 | 4 | 16 | 64)
        and not any(v.dxf.bulge for v in entity.vertices)
    )


def _axes(points):
    p, q, r, s = points
    w, d = math.dist(p, q), math.dist(p, s)
    if not (w > _EPS and d > _EPS and math.isfinite(w + d)):
        return None
    u, v = (q[0] - p[0]) / w, (q[1] - p[1]) / w
    sign = 1 if u * (s[1] - p[1]) > v * (s[0] - p[0]) else -1
    off = (-sign * v * d, sign * u * d)
    error = max(
        math.dist(target, (start[0] + off[0], start[1] + off[1]))
        for target, start in ((s, p), (r, q))
    )
    if error > _EPS:
        return None
    return {
        "xy": [(p[0] + r[0]) / 2, (p[1] + r[1]) / 2],
        "width_m": w,
        "depth_m": d,
        "angle_deg": math.degrees(math.atan2(v, u)),
    }


def footprint(doc, lines, strokes):
    """Only an original closed, straight, horizontal and enclosing rectangle.

    Each line already includes block origins, array cell, nested placements,
    signed scale, OCS and the project transform, in source traversal order.
    """
    candidates = []
    for points, info in zip(lines, strokes, strict=True):
        if not info["closed"] or len(points) != 5 or points[0] != points[-1]:
            continue
        if not _straight(doc.entitydb.get(info["handle"])):
            continue
        axes = _axes(points[:4])
        if not axes:
            continue
        shape = Polygon(points)
        if not shape.is_valid or not shape.area:
            continue
        if not all(
            shape.distance(Point(p)) <= _EPS for stroke in lines for p in stroke
        ):
            continue
        candidates.append(
            (
                axes,
                {
                    "corners": points[:4],
                    "handle": info["handle"],
                    "chain": info["chain"],
                },
            )
        )
        if len(candidates) > 1:
            return None
    return candidates[0] if candidates else None


def _members(width, depth):
    # Common schematic in local U, V, height (m). These are not a schedule,
    # a survey, or one beam per line. The outer edges meet the plan exactly.
    post = min(0.13, 0.12 * min(width, depth))
    for i in (-1, 1):
        for j in (-1, 1):
            yield {
                "role": "post",
                "centre": [i * width * 0.41, j * depth * 0.41, 1.22],
                "size": [post, post, 2.44],
            }
    count = 10
    strip = 0.075 * width
    for i in range(count):
        yield {
            "role": "roof",
            "centre": [(i / (count - 1) - 0.5) * (width - strip), 0, 2.51],
            "size": [strip, depth, 0.14],
        }


def text_anchors(labels):
    """Use the actual TEXT alignment anchor in world coordinates."""
    anchors = {}
    for label in labels:
        if not label.dxf.text.strip():
            continue
        try:
            _, point, end = label.get_placement()
        except (KeyError, ValueError):
            continue
        if end is None:  # two-point spans need further evidence
            anchors[label] = label.ocs().to_wcs(point)
    return anchors


def local_caption(endpoint, anchors):
    """Require a unique nearby caption, within one printed character height."""
    winner = None
    distance = math.inf
    for text, at in anchors.items():
        d = at.distance(endpoint)
        if math.isclose(d, distance, abs_tol=1e-9):
            winner = None
        elif d < distance:
            winner, distance = text, d
    if winner is not None and distance <= winner.dxf.height:
        return winner
    return None


def annotation(path, lead, label, anchors, tip):
    """An adjacent note is context, not a second facility or a specification."""
    at = anchors[label]
    height = label.dxf.height
    below = [
        other
        for other, position in anchors.items()
        if other is not label
        and abs(position.x - at.x) < height / 2
        and 0 < at.y - position.y < 2 * height
    ]
    value = {
        "path": path,
        "leader": lead.dxf.handle,
        "tip": tip,
        "label": label.dxf.handle,
        "text": label.dxf.text.strip(),
    }
    if len(below) == 1:
        value.update(note=below[0].dxf.handle, note_text=below[0].dxf.text.strip())
    return value


def annotate(item, measured, detail, leaders, rows):
    proof = {
        "edition": EDITION,
        "leaders": leaders,
        "schedule": [
            {"text": caption, "value": value, "label": h1, "cell": h2}
            for caption, value, h1, h2 in rows
            if caption == item["label"]
        ],
        "members": [],
        "display": "withheld",
    }
    item["canopy"] = proof
    if not measured:
        proof["reason"] = "수평 직사각형 외곽 하나를 확인할 수 없어 입체 표시 보류"
        return
    axes, frame = measured
    # Keep origin, signed transform, identity and source strokes intact.
    item.update(axes)
    item["inside_detail"] = bool(detail.covers(Point(item["xy"])))
    proof.update(
        display="assumed",
        frame=frame,
        members=list(_members(axes["width_m"], axes["depth_m"])),
    )
