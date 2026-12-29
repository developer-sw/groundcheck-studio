"""Topology diagnostics on line and circular edges, never on display chords."""

from math import atan2, cos, dist, hypot, sin, sqrt

from .boundary_math import JOIN_EPS, along, closest, cross, dot, minus, on_sweep


def _on_arc(e, point):
    return (
        dist(e[:2], point) <= JOIN_EPS
        or dist(e[2:4], point) <= JOIN_EPS
        or on_sweep(e, minus(point, e[4:6]))
    )


def _coincidences(e, f):
    # Shared ends alone are allowed for adjacent edges. An overlapping
    # interval has an end in the other edge, or two identical endpoints.
    for edge, other in ((e, f), (f, e)):
        a, b = edge[:2], edge[2:4]
        if len(edge) == 4:
            mid = along(a, minus(b, a), 0.5)
        else:
            c = edge[4:6]
            t = atan2(a[1] - c[1], a[0] - c[0]) + edge[6] / 2
            mid = along(c, (cos(t), sin(t)), dist(a, c))
        for q in (a, b, mid):
            if dist(closest(other, q), q) <= JOIN_EPS:
                yield q


def _circles(e, f, common):
    c, d = e[4:6], f[4:6]
    r, s = dist(c, e[:2]), dist(d, f[:2])
    v = minus(d, c)
    n = hypot(*v)
    if n <= JOIN_EPS:
        if abs(r - s) <= JOIN_EPS:
            yield from _coincidences(e, f)
        return
    u = (v[0] / n, v[1] / n)
    if common:
        # A known shared endpoint is one root. Reflect it across the axis
        # of centres to test the other. The generic discriminant loses many
        # significant bits at almost tangent, adjacent circular edges.
        p = common[0]
        perp = (-u[1], u[0])
        other = along(p, perp, -2 * dot(minus(p, c), perp))
        if _on_arc(e, other) and _on_arc(f, other):
            yield other
        return
    if n > r + s + JOIN_EPS or n < abs(r - s) - JOIN_EPS:
        return
    x = ((r - s) * (r + s) / n + n) / 2
    foot = along(c, u, x)
    y = sqrt(max(0, (r - x) * (r + x)))
    for h in (y, -y) if y else (0,):
        q = along(foot, (-u[1], u[0]), h)
        if _on_arc(e, q) and _on_arc(f, q):
            yield q


def _hits(e, f, common):
    if len(e) > len(f):
        e, f = f, e
    if len(e) == 7:
        yield from _circles(e, f, common)
        return
    a, b = e[:2], e[2:4]
    v = minus(b, a)
    n = hypot(*v)
    u = (v[0] / n, v[1] / n)
    if len(f) == 4:
        w = minus(f[2:4], f[:2])
        d = cross(u, w)
        if abs(d) <= 1e-14 * hypot(*w):
            yield from _coincidences(e, f)
            return
        offset = minus(f[:2], a)
        x, t = cross(offset, w) / d, cross(offset, u) / d
        if -JOIN_EPS <= x <= n + JOIN_EPS and 0 <= t <= 1:
            yield along(a, u, x)
        return
    c = f[4:6]
    center = minus(c, a)
    x = dot(center, u)
    if common:
        offsets = (2 * x - dot(minus(common[0], a), u),)
    else:
        r, h = dist(c, f[:2]), abs(cross(center, u))
        if h > r + JOIN_EPS:
            return
        y = sqrt(max(0, (r - h) * (r + h)))
        offsets = (x + y, x - y) if y else (x,)
    for t in offsets:
        if -JOIN_EPS <= t <= n + JOIN_EPS:
            q = along(a, u, t)
            if _on_arc(f, q):
                yield q


def _bounds(e):
    a, b = e[:2], e[2:4]
    if len(e) == 7:
        x, y = e[4:6]
        r = dist(a, (x, y))
        return (x - r, x + r, y - r, y + r)
    return (min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1]))


def contacts(paths):
    """Count intersecting edge pairs and keep one witness, not a defect count."""
    rows = []
    for loop, path in enumerate(paths):
        edges = [e for e in path if len(e) == 7 or e[:2] != e[2:4]]
        rows.extend((*_bounds(e), loop, i, len(edges), e) for i, e in enumerate(edges))
    rows.sort(key=lambda r: r[0])
    first = None
    count = 0
    budget = 50_000
    for index, (_, right, low, high, loop, i, size, e) in enumerate(rows):
        for j in range(index + 1, len(rows)):
            left, _, y1, y2, other, k, _, f = rows[j]
            if left > right + JOIN_EPS:
                break
            if y1 > high + JOIN_EPS or y2 < low - JOIN_EPS:
                continue
            budget -= 1
            if budget < 0:
                return None, None
            common = []
            if loop == other:
                if (i + 1) % size == k:
                    common.append(e[2:4])
                if (k + 1) % size == i:
                    common.append(f[2:4])
            for q in _hits(e, f, common):
                if all(dist(p, q) > JOIN_EPS for p in common):
                    count += 1
                    first = first or list(q)
                    break
    return count, first
