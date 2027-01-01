"""Read the stored display sequence of a legacy POLYLINE, before any placement."""

from math import isfinite

from ezdxf.lldxf.const import (
    POLYLINE_CURVE_FIT_VERTICES_ADDED as CURVE,
)
from ezdxf.lldxf.const import (
    POLYLINE_SPLINE_FIT_VERTICES_ADDED as SPLINE,
)
from ezdxf.lldxf.const import (
    VTX_EXTRA_VERTEX_CREATED as EXTRA,
)
from ezdxf.lldxf.const import (
    VTX_SPLINE_FRAME_CONTROL_POINT as CONTROL,
)
from ezdxf.lldxf.const import (
    VTX_SPLINE_VERTEX_CREATED as SAMPLE,
)

from . import Unsupported


def display_vertices(entity, attributes, budget):
    """Return fitted vertices or None for a regular polyline.

    Curve fitting adds samples *between* through points. Spline fitting stores
    a second, non-drawing cage. Neither the number nor the order of controls
    identifies the fitted path. Coordinates are still in the source frame.
    """
    vertices = entity.vertices
    if not (entity.is_2d_polyline or entity.is_3d_polyline):
        return None
    if len(vertices) > budget:
        raise Unsupported("polyline vertex limit")
    flags = entity.dxf.flags
    mode = flags & (CURVE | SPLINE)
    if not mode and not any(v.dxf.flags & (CONTROL | SAMPLE | EXTRA) for v in vertices):
        return None
    if mode not in (SPLINE, CURVE):
        raise Unsupported("conflicting or missing polyline fit flags")

    indices = []
    records = []
    generated = False
    for i, vertex in enumerate(vertices):
        f = vertex.dxf.flags
        point = vertex.dxf.location
        bulge = vertex.dxf.bulge
        if not all(map(isfinite, (*point, bulge))):
            raise Unsupported("non-finite polyline fit record")
        records.append(
            {
                "handle": vertex.dxf.get("handle") or "",
                "flags": f,
                "point": list(point),
                "bulge": bulge,
            }
        )
        if mode == SPLINE:
            if bool(f & CONTROL) == bool(f & SAMPLE):
                raise Unsupported("ambiguous spline fit vertex")
            if f & CONTROL:
                continue
            generated = True
        elif f & (SAMPLE | CONTROL):
            raise Unsupported("spline flags in curve fit")
        elif f & EXTRA:
            generated = True

        # Only collapse exact, consecutive samples, never a control or a
        # distinct turn. The outgoing bulge belongs to the *last* sample.
        if indices:
            prev = vertices[indices[-1]].dxf
            if point == prev.location:
                if prev.bulge:
                    raise Unsupported("zero chord in fitted arc")
                if bulge:
                    indices[-1] = i
                continue
        indices.append(i)

    # SPLINETYPE alone does not specify the saved sampling, knots or end
    # conditions. Without a display sequence there is no exact fallback.
    if not generated or len(indices) < (3 if entity.is_closed else 2):
        raise Unsupported("missing or incomplete polyline fit sequence")
    if entity.is_closed:
        first, last = (vertices[i].dxf for i in (indices[0], indices[-1]))
        if first.location == last.location and (last.bulge or len(indices) < 4):
            raise Unsupported("degenerate polyline fit closure")
    attributes["polyline_fit"] = {
        "mode": "spline" if mode == SPLINE else "curve",
        "flags": flags,
        "smooth_type": entity.dxf.smooth_type,
        "records": records,
        "display_indices": indices,
    }
    return [vertices[i] for i in indices]
