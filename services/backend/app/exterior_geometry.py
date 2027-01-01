"""Finite, oriented CAD edges. Display tessellation never decides coincidence."""

import math

# Metric transfer tolerance shared with the building review. Matching does
# not extend either of the two finite domains or move any source endpoint.
MATCH_M = 1e-4
DISPLAY_M = 5e-5
INDEX_M = 0.001


def delta(a, b):
    return a[0] - b[0], a[1] - b[1]


def length(edge):
    if "center" in edge:
        return abs(edge["radius_m"] * edge["sweep_rad"])
    return math.dist(edge["start"], edge["end"])


def curve(a, b, center, sweep):
    r = math.dist(a, center)
    if not 0 < r or not 0 < abs(sweep) <= math.tau + 1e-10:
        raise ValueError("INVALID_ARC")
    if not math.isclose(r, math.dist(b, center), abs_tol=1e-7):
        raise ValueError("INVALID_ARC")
    return {"start": a, "end": b, "center": center, "sweep_rad": sweep, "radius_m": r}


def at(edge, t):
    a, b = edge["start"], edge["end"]
    if t <= 0:
        return a
    if t >= 1:
        return b
    if "center" not in edge:
        return [x + t * (y - x) for x, y in zip(a, b, strict=True)]
    c = edge["center"]
    dx, dy = delta(a, c)
    w = edge["sweep_rad"] * t
    return [
        a[0] - dx * 2 * math.sin(w / 2) ** 2 - dy * math.sin(w),
        a[1] + dx * math.sin(w) - dy * 2 * math.sin(w / 2) ** 2,
    ]


def flatten(edge, tolerance=DISPLAY_M):
    if "center" not in edge:
        return [edge["start"], edge["end"]]
    # r(1 - cos(w/2)) = 2 r sin²(w/4), stable even at large radii.
    step = 4 * math.asin(math.sqrt(min(0.5, tolerance / (2 * edge["radius_m"]))))
    if not step:
        raise ValueError("DXF_RESOURCE_LIMIT")
    count = math.ceil(abs(edge["sweep_rad"]) / step)
    if count > 16384:
        raise ValueError("DXF_RESOURCE_LIMIT")
    return [at(edge, j / count) for j in range(count + 1)]


def overlaps(a, b):
    """Return every finite interval, with oriented parameters on both sources."""
    if ("center" in a) != ("center" in b):
        return []
    size = length(a)
    if min(size, length(b)) <= MATCH_M:
        return []
    if "center" in a:
        error = math.dist(a["center"], b["center"]) + abs(a["radius_m"] - b["radius_m"])
        if error > MATCH_M:
            return []
        sweep = a["sweep_rad"]

        def angle(e):
            x, y = delta(e["start"], e["center"])
            return math.atan2(y, x)

        start = angle(b) - angle(a)
        # The source domains can face opposite ways and wrap at 0°.
        parts = []
        for k in range(-2, 3):
            l = (start + k * math.tau) / sweep
            r = l + b["sweep_rad"] / sweep
            lo, hi = max(0, min(l, r)), min(1, max(l, r))
            if hi > lo:
                parts.append((l, r))
    else:
        ux, uy = (v / size for v in delta(a["end"], a["start"]))
        p, q = [delta(b[k], a["start"]) for k in ("start", "end")]
        error = max(abs(x * uy - y * ux) for x, y in (p, q))
        if error > MATCH_M:
            return []
        i, j = [(x * ux + y * uy) / size for x, y in (p, q)]
        parts = [(i, j)]
    result = []
    for i, j in parts:
        start, stop = max(0, min(i, j)), min(1, max(i, j))
        common = (stop - start) * size
        if common <= MATCH_M:
            continue
        result.append(
            {
                "start": start,
                "stop": stop,
                "green_from": max(0, min(1, (start - i) / (j - i))),
                "green_to": max(0, min(1, (stop - i) / (j - i))),
                "reversed": i > j,
                "length_m": common,
                "other_m": length(b),
                "residual_m": max(0, size - common),
                "offset_m": error,
            }
        )
    return sorted(result, key=lambda span: span["start"])
