"""One centre against a source curve and a separately adopted polygon."""

from math import dist

import numpy as np

from .boundary_math import witness


def _adopted(polygons, p):
    rings = (ring for poly in polygons for ring in poly)
    best = float("inf")
    result = None
    for loop, ring in enumerate(rings):
        # Keep the original edge index, including repeated vertices. A
        # single bed can contain thousands of accepted chords.
        xy = np.asarray(ring, dtype=float)[:, :2]
        v = xy[1:] - xy[:-1]
        lengths = np.einsum("ij,ij->i", v, v)
        projections = np.einsum("ij,ij->i", p - xy[:-1], v)
        fractions = np.divide(
            projections, lengths, out=np.zeros_like(projections), where=lengths > 0
        )
        feet = xy[:-1] + v * np.clip(fractions, 0, 1)[:, None]
        errors = feet - p
        squared = np.einsum("ij,ij->i", errors, errors)
        squared[lengths == 0] = np.inf
        idx = int(np.argmin(squared))
        q = feet[idx].tolist()
        d = dist(p, q)
        if d < best:
            best = d
            result = witness(loop, idx, xy[idx : idx + 2].ravel().tolist(), q)
    return result


def disagrees(source_distance, distance):
    # Perimeter contact is its own state. Neither side is a crown metric.
    if source_distance is None:
        return False
    return (source_distance < 0) != (distance < 0) or (source_distance > 0) != (
        distance > 0
    )


def explain(source, reading, p, distance, polygons):
    value, near, hold = reading
    reason = hold or source["reason"]
    status = "unavailable" if value is None else "review" if reason else "measured"
    relation = (
        "different"
        if disagrees(value, distance)
        else "indeterminate"
        if reason
        else "consistent"
    )
    return {
        "source_arc_count": source["source_arc_count"],
        "source_distance_m": value,
        "detail": {
            "status": status,
            "relation": relation,
            "reason": reason,
            "contacts": source["contacts"],
            "contact_xy": source["contact_xy"],
            "nearest_source": near,
            "nearest_adopted": _adopted(polygons, p),
        },
    }
