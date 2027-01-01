"""Read filled boundaries in their own OCS, including holes and islands."""

import math
from itertools import islice

from ezdxf.entities.boundary_paths import ArcEdge, LineEdge, PolylinePath
from ezdxf.math import Vec3, bulge_to_arc
from shapely.geometry import Polygon

from .dxf import MAX_CURVE_SEGMENTS, MAX_POINTS, Unsupported, circular_arc

MAX_LOOPS = 256


def limited_curve(points):
    values = list(islice(points, MAX_CURVE_SEGMENTS + 2))
    if len(values) > MAX_CURVE_SEGMENTS + 1:
        raise Unsupported("curve tessellation exceeds precision budget")
    return values


def _sweep(start, end):
    return (end - start) % math.tau or math.tau


def _polyline(boundary, place, tolerance, attributes):
    vertices = boundary.vertices
    if not boundary.is_closed and vertices and vertices[0][:2] != vertices[-1][:2]:
        raise Unsupported("open hatch polyline boundary")
    if len(vertices) > MAX_POINTS:
        raise ValueError("DXF_RESOURCE_LIMIT")
    for index, (x, y, bulge) in enumerate(vertices):
        a = (x, y)
        b = vertices[(index + 1) % len(vertices)][:2]
        yield place(Vec3(a))
        if bulge:
            if a == b:
                raise Unsupported("degenerate hatch bulge")
            center, start, end, radius = bulge_to_arc(a, b, bulge)
            pts = circular_arc(
                Vec3(center), radius, start, _sweep(start, end), place, tolerance
            )
            yield from pts[1:-1] if bulge > 0 else reversed(pts[1:-1])
    if vertices:
        yield place(Vec3(vertices[0][:2]))


def _join(previous, next_point, tolerance, attributes, closing):
    residual = previous.distance(next_point)
    rounding = max(
        1e-12, 32 * max(math.ulp(x) for p in (previous, next_point) for x in p)
    )
    if residual <= rounding:
        return
    if residual > tolerance:
        raise Unsupported(
            "open hatch edge boundary" if closing else "gap in hatch boundary"
        )
    proposal = attributes.setdefault(
        "cad_topology_proposal",
        {
            "method": "align_edge_endpoints",
            "state": "invalid_after_alignment",
            "tolerance_source_units": tolerance,
            "max_gap_source_units": 0.0,
            "gaps": [],
        },
    )
    if len(proposal["gaps"]) >= 32:
        raise Unsupported("too many hatch edge gaps for an alignment proposal")
    proposal["gaps"].append(
        {"from": list(previous), "to": list(next_point), "closing": closing}
    )
    proposal["max_gap_source_units"] = max(proposal["max_gap_source_units"], residual)


def _edges(boundary, place, tolerance, attributes):
    previous = first = None
    for edge in boundary.edges:
        if isinstance(edge, LineEdge):
            pts = [place(Vec3(edge.start)), place(Vec3(edge.end))]
        elif isinstance(edge, ArcEdge):
            start, end = math.radians(edge.start_angle), math.radians(edge.end_angle)
            pts = circular_arc(
                Vec3(edge.center),
                edge.radius,
                start,
                _sweep(start, end),
                place,
                tolerance,
            )
            if not edge.ccw:
                pts.reverse()
        else:
            pts = [
                place(Vec3(p))
                for p in limited_curve(edge.construction_tool().flattening(tolerance))
            ]
            if not getattr(edge, "ccw", True):
                pts.reverse()
        if not pts:
            raise Unsupported("empty hatch edge")
        if previous is None:
            first = pts[0]
            yield first
        else:
            _join(previous, pts[0], tolerance, attributes, False)
        previous = pts[-1]
        yield from pts[1:]
    if first is None:
        raise Unsupported("open hatch edge boundary")
    _join(previous, first, tolerance, attributes, True)


def hatch_surfaces(
    entity, tolerance, attributes, point_budget, charge, *, source_rings=None
):
    """Return one polygon per filled shell. Never repair invalid boundaries."""
    if not 0 < len(entity.paths) <= MAX_LOOPS:
        raise Unsupported("hatch boundary count out of range")
    elevation = entity.dxf.elevation.z
    ocs = entity.ocs()

    def place(point):
        return ocs.to_wcs(point.replace(z=elevation))

    attributes["hatch_style"] = entity.dxf.hatch_style
    attributes["boundary_flags"] = [b.path_type_flags for b in entity.paths]
    attributes["source_boundary_handles"] = [
        list(b.source_boundary_objects) for b in entity.paths
    ]
    attributes["source_elevation"] = elevation
    attributes["source_extrusion"] = list(ocs.uz)
    polygons, rings = [], []
    remaining = point_budget
    for index, boundary in enumerate(entity.paths):
        source = _polyline if isinstance(boundary, PolylinePath) else _edges
        points = []
        try:
            points.extend(
                islice(source(boundary, place, tolerance, attributes), remaining + 1)
            )
        finally:
            charge(len(points))  # malformed paths also consume the document's budget
        remaining -= len(points)
        if remaining < 0:
            raise ValueError("DXF_RESOURCE_LIMIT")
        xy = [[p.x, p.y] for p in points]
        if len(xy) < 4 or not all(math.isfinite(v) for p in xy for v in p):
            raise Unsupported("invalid hatch boundary coordinates")
        xy[-1] = xy[0].copy()  # closed in source, reconcile trigonometric roundoff
        polygon = Polygon(xy)
        if polygon.is_empty or not polygon.is_valid or polygon.area <= 0:
            attributes["invalid_boundary_index"] = index
            attributes["unaccepted_source_geometry"] = {
                "type": "polygon",
                "rings": [xy],
            }
            raise Unsupported("invalid or self-intersecting hatch boundary")
        polygons.append(polygon)
        rings.append(xy)
    parents = []
    for i, ring in enumerate(polygons):
        containers = []
        for j, other in enumerate(polygons):
            if i == j:
                continue
            if ring.boundary.intersects(other.boundary):
                attributes["intersecting_boundary_indices"] = [i, j]
                raise Unsupported("touching, crossing or duplicate hatch boundaries")
            if other.contains(ring):
                containers.append(j)
        parents.append(
            min(containers, key=lambda j: polygons[j].area) if containers else None
        )
    depths = []
    for parent in parents:
        depth = 0
        while parent is not None:
            depth += 1
            parent = parents[parent]
        depths.append(depth)
    style = entity.dxf.hatch_style
    if style not in (0, 1, 2):
        raise Unsupported("unknown hatch fill style")
    attributes["boundary_depths"] = depths
    surfaces = []
    for i, depth in enumerate(depths):
        if depth % 2 or (style != 0 and depth > 0):
            continue
        holes = [
            rings[j] for j, parent in enumerate(parents) if parent == i and style != 2
        ]
        surfaces.append({"type": "polygon", "rings": [rings[i], *holes]})
    if proposal := attributes.get("cad_topology_proposal"):
        proposal.update(state="needs_review", geometries=surfaces)
        raise Unsupported("endpoint alignment proposed; original hatch is open")
    if source_rings is not None:
        # Keep input loop indices even for islands suppressed by the fill style.
        source_rings.extend(rings)
    return surfaces
