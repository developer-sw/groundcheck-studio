"""Read drawing-north candidates, never infer geographic north or site coordinates.

The convention for a named compass symbol is local +Y. An unlabelled block
needs a crossed circle and a drawn N above its centre. Other symbols are left
unresolved. Paper space is useful only with an unambiguous plan viewport.
"""

import math
import re
from itertools import pairwise

from ezdxf import DXFError
from ezdxf.lldxf.const import VSF_PERSPECTIVE_MODE, VSF_TURN_VIEWPORT_OFF
from ezdxf.math import Matrix44
from ezdxf.xclip import XClip

from .adapters.dxf import MAX_ENTITIES, MAX_NESTING
from .adapters.dxf_instances import MAX_DEFINITION_ENTITIES, MAX_INSTANCES

_NORTH = re.compile(
    r"(?:north(?:[ _-]?arrow)?|방위(?:표|기호)?|북향표)[ _-]*\d*",
    re.IGNORECASE,
)


def _linework(entity):
    if entity.dxftype() == "LINE":
        yield entity.dxf.start, entity.dxf.end
    elif entity.dxftype() == "LWPOLYLINE" and not entity.has_arc:
        yield from pairwise(entity.vertices_in_wcs())


def _drawn_n(circle, segments):
    """Require two uprights joined by a descending diagonal outside the ring."""
    radius = circle.dxf.radius
    if radius <= 0 or circle.dxf.extrusion.z != 1:
        return False
    center = circle.dxf.center
    tol = 0.025 * radius  # stroke-end tolerance, independent of source units
    vertical = horizontal = False
    stems, diagonals = [], []
    for start, end in segments:
        x, y = start.x - center.x, start.y - center.y
        u, v = end.x - center.x, end.y - center.y
        # The indicator shaft may end at the crossbar rather than crossing it.
        vertical |= (
            max(abs(x), abs(u)) <= tol
            and min(y, v) <= tol
            and max(y, v) >= -tol
            and abs(y - v) > 3 * tol
        )
        horizontal |= max(abs(y), abs(v)) <= tol and x * u < 0
        if min(y, v) < radius - tol or abs(y - v) < 3 * tol:
            continue
        if abs(x - u) < tol:
            stems.append(((x + u) / 2, min(y, v), max(y, v)))
        elif (x - u) * (y - v) < 0:
            diagonals.append(sorted(((x, y), (u, v))))
    if not (vertical and horizontal):
        return False
    for (left, top), (right, bottom) in diagonals:
        if not (left < 0 < right and abs(left + right) < 2 * tol):
            continue
        if all(
            any(
                max(abs(x - target), abs(a - bottom), abs(b - top)) <= tol
                for x, a, b in stems
            )
            for target in (left, right)
        ):
            return True
    return False


def _symbol(block, visible):
    # Classify the definition once, without expanding strokes on every placement.
    if len(block) > MAX_DEFINITION_ENTITIES:
        return None
    segments, circles = [], []
    for item in block:
        if not visible(item):
            continue
        if item.dxftype() == "CIRCLE":
            circles.append(item)
        for start, end in _linework(item):
            if not start.isclose(end):
                segments.append((start, end))
            if len(segments) > 256:  # complex linework is not a simple compass
                return None
    if segments and _NORTH.fullmatch(block.name.strip()):
        return "symbol"
    if len(circles) == 1 and _drawn_n(circles[0], segments):
        return "geometry"
    return None


def _plan_view(layout):
    # Viewport 1 is the paper itself. Several active views may have different
    # twists; never select one by layout order or automatically open an XREF.
    views = [
        v
        for v in layout.query("VIEWPORT")
        if v.dxf.id > 1 and v.dxf.status > 0 and not v.dxf.flags & VSF_TURN_VIEWPORT_OFF
    ]
    if len(views) != 1:
        return None
    vp = views[0]
    if (
        not vp.is_top_view
        or vp.dxf.flags & VSF_PERSPECTIVE_MODE
        or not 0 < vp.dxf.view_height < math.inf
        or not math.isfinite(vp.dxf.view_twist_angle)
    ):
        return None
    return vp


def _bearing(transform, matrix, twist):
    # ezdxf consumes INSERT rotations in degrees, including nested OCS and
    # signed scales. Transform a direction, never a translated insertion point.
    axis = transform.transform_direction((0, 1, 0))
    if not 0 < axis.magnitude < math.inf or abs(axis.z) > axis.magnitude * 1e-9:
        return None
    # Paper = R(+twist) * model. Invert only for paper symbols.
    cad = axis.rotate_deg(-twist)
    x = matrix[0] * cad.x + matrix[1] * cad.y
    y = matrix[3] * cad.x + matrix[4] * cad.y
    if not 0 < math.hypot(x, y) < math.inf:
        return None

    def clockwise(dx, dy):
        angle = math.degrees(math.atan2(dx, dy)) % 360
        return 0.0 if angle == 360 else angle

    return clockwise(cad.x, cad.y), clockwise(x, y)


def read_bearings(doc, role, matrix):
    """Return review evidence for visible, reachable placements only."""
    results = []
    definitions = {}
    layers = {
        layer.dxf.name.casefold()
        for layer in doc.layers
        if layer.is_off() or layer.is_frozen()
    }
    remaining = MAX_INSTANCES

    def visible(item):
        return not item.dxf.invisible and item.dxf.layer.casefold() not in layers

    def walk(layout, parent, path, stack, rotations, vp):
        nonlocal remaining
        for item in layout:
            if item.dxftype() != "INSERT" or not visible(item):
                continue
            remaining -= 1
            if remaining < 0:
                raise ValueError("Bearing search limit exceeded")
            block = item.block()
            if (
                not block
                or block.block.is_xref
                or block.block.is_xref_overlay
                or item.mcount != 1
                or XClip(item).has_clipping_path
            ):
                continue
            key = block.block_record_handle
            if key in stack or len(stack) >= MAX_NESTING:
                continue
            if key not in definitions:
                children = list(block.query("INSERT"))
                # An enclosing block may have a related name and border lines.
                # Only its actual symbol carries the full chain of rotations.
                definitions[key] = (
                    None if children else _symbol(block, visible),
                    children,
                )
            symbol, children = definitions[key]
            if not symbol and not children:
                continue
            trail = (*path, item.dxf.handle)
            angles = [*rotations, item.dxf.rotation]
            world = item.matrix44() @ parent
            if symbol:
                bearing = _bearing(world, matrix, vp.dxf.view_twist_angle if vp else 0)
                if bearing is not None:
                    results.append(
                        {
                            "role": role,
                            "space": "paper" if vp else "model",
                            "path": "/".join(trail),
                            "definition": key,
                            "rotations_deg": angles,
                            "viewport": vp.dxf.handle if vp else None,
                            "twist_deg": vp.dxf.view_twist_angle if vp else None,
                            "cad_azimuth_deg": bearing[0],
                            "azimuth_deg": bearing[1],
                            "basis": symbol,
                        }
                    )
            else:
                walk(children, world, trail, stack + (key,), angles, vp)

    try:
        if (
            len(matrix) != 9
            or not all(math.isfinite(v) for v in matrix)
            or list(matrix[6:]) != [0, 0, 1]
            or matrix[0] * matrix[4] == matrix[1] * matrix[3]
        ):
            return []
        for layout in doc.layouts:
            if len(layout) > MAX_ENTITIES:
                return []
            vp = None if layout.is_modelspace else _plan_view(layout)
            if layout.is_modelspace or vp is not None:
                walk(layout, Matrix44(), (), (), [], vp)
    except (DXFError, ArithmeticError, ValueError, TypeError, LookupError):
        # Optional orientation evidence must not prevent fixed-light review.
        return []
    return results
