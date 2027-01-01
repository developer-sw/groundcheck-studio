"""Nearest points and winding of *source* edges, in project metres.

An edge stores its two endpoints, then (for an arc) centre and signed
sweep. A single complete ellipse stores centre and two orthogonal axes.
Endpoints are retained, including repeated vertices, for original indexing.
No polygonization, snapping, repair, or choice of an interior component.
"""

from math import atan2, copysign, dist, fsum, hypot, tau

# Predicate precision for shared endpoints. The caller applies the established
# centre-contact tolerance to distances, independently of the display chord.
JOIN_EPS = 1e-10


def minus(p, q):
    return (p[0] - q[0], p[1] - q[1])


def dot(p, q):
    return p[0] * q[0] + p[1] * q[1]


def cross(p, q):
    return p[0] * q[1] - p[1] * q[0]


def along(a, v, t):
    return [a[0] + t * v[0], a[1] + t * v[1]]


def on_sweep(edge, vector):
    start = (edge[0] - edge[4], edge[1] - edge[5])
    theta = atan2(cross(start, vector), dot(start, vector))
    return (theta if edge[6] > 0 else -theta) % tau <= abs(edge[6])


def closest(edge, p):
    a, b = edge[:2], edge[2:4]
    if len(edge) == 4:
        v = minus(b, a)
        length2 = dot(v, v)
        t = dot(minus(p, a), v) / length2 if length2 else 0
        return along(a, v, max(0, min(t, 1)))
    c = edge[4:6]
    v = minus(p, c)
    n = hypot(*v)
    if n and on_sweep(edge, v):
        return along(c, v, dist(a, c) / n)
    return a if dist(a, p) <= dist(b, p) else b


def angle(edge, p):
    """Change of argument about p. Endpoint hits and tangencies need no ray.

    From outside a circle even a major arc subtends its principal angle.
    From inside, the argument varies monotonically in the direction of
    travel. Unwrap once if necessary (including a full circle).
    """
    a, b = edge[:2], edge[2:4]
    u, v = minus(a, p), minus(b, p)
    principal = atan2(cross(u, v), dot(u, v))
    if len(edge) == 7:
        c, sweep = edge[4:6], edge[6]
        if dist(p, c) < dist(a, c):
            if abs(sweep) == tau:
                return sweep
            if sweep * principal < 0:
                return principal + copysign(tau, sweep)
    return principal


def winding(edges, p):
    return fsum(angle(e, p) for e in edges) / tau


def _ellipse(edge, p):
    # Lagrange multiplier of the nearest point in the first quadrant.
    c, u, v = edge[:2], edge[2:4], edge[4:]
    a, b = hypot(*u), hypot(*v)
    if a < b:
        a, b, u, v = b, a, v, u
    d = minus(p, c)
    x, y = dot(u, d) / a, dot(v, d) / b
    inside = (x / a) ** 2 + (y / b) ** 2 < 1
    h = (a - b) * (a + b)
    if not y:
        # The nearest point may be off the major axis even when p is on it.
        px = min(a, a * a * abs(x) / h) if h else a
        py = b * max(0, 1 - (px / a) ** 2) ** 0.5
    else:
        # Parameter is lambda + b² to avoid subtracting two near-equal
        # numbers for an interior point close to the major axis.
        low, high = b * abs(y), hypot(a * x, b * y)
        for _ in range(80):
            t = (low + high) / 2
            if hypot(a * x / (h + t), b * y / t) > 1:
                low = t
            else:
                high = t
        px, py = a * a * abs(x) / (h + high), b * b * abs(y) / high
    foot = along(along(c, u, copysign(px / a, x)), v, copysign(py / b, y))
    return (-1 if inside else 1) * dist(foot, p), foot


def locate(source, p, eps):
    """Signed diagnostic distance, a nearest primitive and any hold reason."""
    if not source["included"]:
        return None, None, source["reason"]
    travel = 0
    minimum = float("inf")
    for index in source["included"]:
        ring = source["paths"][index]
        if len(ring[0]) == 6:
            value, xy = _ellipse(ring[0], p)
            return (
                (0.0 if abs(value) <= eps else value),
                witness(index, 0, ring[0], xy),
                None,
            )
        for i, e in enumerate(ring):
            if len(e) == 4 and e[:2] == e[2:4]:
                continue
            q = closest(e, p)
            distance = dist(q, p)
            if distance < minimum:
                minimum, near = distance, witness(index, i, e, q)
        travel += winding(ring, p)
    if minimum <= eps:
        return 0.0, near, None
    turns = round(travel)
    if abs(travel - turns) > 1e-3:
        return None, None, "원문 끝점 정밀도로 이 위치의 회전수를 확정할 수 없습니다."
    return -minimum if turns % 2 else minimum, near, None


def witness(index, i, edge, point):
    return {"loop_idx": index, "edge_idx": i, "segment": edge, "xy": list(point)}
