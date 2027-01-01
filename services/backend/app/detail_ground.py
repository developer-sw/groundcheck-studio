"""World-registered ground cover for the standalone review file.

Render the vector layers once at a fixed density independent of browser zoom.
The UV equation and original clipped plan paths are retained with the file.
"""

import math
import random
from itertools import pairwise

import numpy as np
from PIL import Image, ImageDraw
from shapely import constrained_delaunay_triangles, get_coordinates, orient_polygons
from shapely.geometry import Polygon

from . import detail_surfaces
from .detail_mesh import require_budget, valid

# Identical paint order to siteSurface. Never bake study controls (text,
# annotations, comparison view, sunlight overlays) or a selected feature.
PALETTE = {
    "site": "#d7d3c6",
    "paving": "#d6c4a8",
    "artificial": "#b2ca8f",
    "natural": "#9dbd78",
    "water": "#68babe",
    "shrub": "#63894a",
    "groundcover": "#bbab75",
}
SWATCH = {
    "groundcover": ("#e8c193", "#f9ead4", "#c7ce75", "#818d3d"),
    "shrub": ("#467647", "#598f52", "#8bab50", "#a7b663"),
    "natural": ("#aec77e", "#8db368"),
    "artificial": ("#bcd390", "#a7c182"),
}


def _paint_patch(layer, kind, rings, scale, seed):
    """Clip material strokes against exterior AND holes before compositing."""
    randomize = random.Random(seed)
    width, height = layer.size
    points = rings[0]
    x0 = max(0, min(x for x, y in points))
    y0 = max(0, min(y for x, y in points))
    x1 = min(width, max(x for x, y in points) + 1)
    y1 = min(height, max(y for x, y in points) + 1)
    if x1 <= x0 or y1 <= y0:
        return
    size = w, h = (x1 - x0, y1 - y0)
    mask = Image.new("L", size)
    stencil = ImageDraw.Draw(mask)
    for i, ring in enumerate(rings):
        stencil.polygon([(x - x0, y - y0) for x, y in ring], fill=0 if i else 255)
    patch = Image.new("RGB", size, PALETTE[kind])
    brush = ImageDraw.Draw(patch)
    area = w * h / (scale * scale)
    if kind == "water":
        for y in range(h):
            brush.line(
                [(0, y), (w, y)],
                fill=(
                    54 + round(78 * y / h),
                    138 + round(67 * y / h),
                    149 + round(39 * y / h),
                ),
            )
        for _ in range(min(2500, math.ceil(area * 1.6))):
            x = randomize.randrange(w)
            y = randomize.randrange(h)
            brush.line(
                [
                    (x, y),
                    (x + 0.18 * scale, y - 0.03 * scale),
                    (x + (0.28 + 0.7 * randomize.random()) * scale, y + 0.015 * scale),
                ],
                fill="#abdacf",
                width=max(1, round(0.068 * scale)),
            )
    elif kind == "paving":
        for k in range(0, h, max(2, round(0.5 * scale))):
            brush.line(
                [(0, k), (w, k)], fill="#c4b298", width=max(1, round(0.04 * scale))
            )
        for k in range(0, w, max(2, round(0.8 * scale))):
            brush.line(
                [(k, 0), (k, h)], fill="#c4b298", width=max(1, round(0.04 * scale))
            )
    else:
        dense = kind in ("groundcover", "shrub")
        for _ in range(min(15000, math.ceil(area * (12 if dense else 1.25)))):
            x = randomize.randrange(w)
            y = randomize.randrange(h)
            r = scale * (0.07 + randomize.random() * (0.22 if dense else 0.34))
            brush.ellipse(
                (x - r, y - r, x + r, y + r), fill=randomize.choice(SWATCH[kind])
            )
    layer.paste(patch, (x0, y0), mask)


def _atlas(layers, bounds):
    left, bottom, right, top = bounds
    width, depth = right - left, top - bottom
    valid(min(width, depth) > 0)
    longest = 4096
    scale = longest / max(width, depth)
    w, h = max(1, round(width * scale)), max(1, round(depth * scale))

    def project(points):
        return [
            (round((x - left) * w / width), round((top - y) * h / depth))
            for x, y in points
        ]

    image = Image.new("RGB", (w, h), PALETTE["site"])
    draw = ImageDraw.Draw(image)
    remaining = w * h * 24
    for kind in PALETTE:
        if kind == "site":
            continue
        for area in layers["areas"]:
            if area["kind"] != kind:
                continue
            for i, poly in enumerate(area["polygons"]):
                rings = [project(r) for r in poly]
                x, y = zip(*rings[0], strict=True)
                remaining -= min(max(x) - min(x) + 1, w) * min(max(y) - min(y) + 1, h)
                require_budget(remaining >= 0)
                _paint_patch(image, kind, rings, scale, area["path"] + str(i))
                for ring in rings:
                    draw.line(
                        ring,
                        fill="#e4f3eb" if kind == "water" else "#818b65",
                        width=max(
                            1, round(scale * (0.32 if kind == "water" else 0.09))
                        ),
                        joint="curve",
                    )
    splits = {
        q["source"]["handle"]: q["remainder"]
        for q in (layers.get("annex") or {}).get("street", {}).get("sources", [])
    }
    for item in (layers.get("annex") or {}).get("items", []):
        if item["drawing"] == "base" and "label" not in item and item["path"] in splits:
            splits[item["path"]] = []
    routes = (layers.get("annex") or {}).get("routes") or {}
    promoted = set(routes.get("aliases", [])) | {
        p["path"] for p in routes.get("paths", [])
    }
    for line in layers["lines"]:
        if line["path"] in promoted:
            continue
        for segment in splits.get(line["path"], [line["points"]]):
            draw.line(
                project(segment),
                fill="#999788",
                width=max(1, round(scale * 0.095)),
                joint="curve",
            )
    overlays = set(
        (layers.get("annex") or {}).get("surfaces", {}).get("fixture_paths", [])
    )
    for fixture in layers["fixtures"]:
        if fixture["path"] in overlays or fixture["kind"] in ("play", "exercise"):
            # Issued separately as complete, addressable source paths.
            continue
        parking = fixture["kind"] == "parking"
        for line in fixture["lines"]:
            draw.line(
                project(line),
                fill="#fff9eb" if parking else "#6e5239",
                width=max(1, round((0.115 if parking else 0.095) * scale)),
                joint="curve",
            )
    return image


def _terrain(paths, origin, height):
    caps = []
    sides = []
    for polygon in paths:
        rings = [(np.asarray(r) - origin).astype("<f4") for r in polygon]
        poly = orient_polygons(Polygon(rings[0], rings[1:]))
        valid(poly.is_valid and poly.area > 0)
        triangles = orient_polygons(constrained_delaunay_triangles(poly))
        caps.append(get_coordinates(triangles).reshape(-1, 4, 2)[:, :3])
        if height:
            for ring in [poly.exterior, *poly.interiors]:
                for a, b in pairwise(ring.coords):
                    if a != b:
                        x, z = a[0], -a[1]
                        u, v = b[0], -b[1]
                        sides.extend(
                            [(x, 0, z), (u, 0, v), (u, height, v), (x, height, z)]
                        )
    xz, index = np.unique(
        np.concatenate(caps).reshape(-1, 2), axis=0, return_inverse=True
    )
    indices = index.reshape(-1, 3)
    return xz, indices, sides


def _cap(doc, area, material, bounds, height, *, origin=None, surface=False):
    # Triangulate in the same local Float32 lattice that readers will see.
    # A single building-scale offset keeps adjacent rings and caps aligned.
    paths = area["polygons"]
    if origin is None:
        points = np.array([pt for poly in paths for pt in poly[0]])
        origin = (points.min(0) + points.max(0)) / 2
    if surface:
        grid = area["grid"]
        valid(not height and np.array_equal(grid["origin"], origin))
        xz, indices = np.asarray(grid["xy"]), np.asarray(grid["triangles"])
        sides = []
    else:
        xz, indices, sides = _terrain(paths, origin, height)
    uv = None
    if bounds:
        left, bottom, right, top = bounds
        flat = xz + origin
        uv = (flat - [left, top]) / [right - left, bottom - top]
    positions = np.column_stack((xz[:, 0], np.full(len(xz), height), -xz[:, 1]))
    parts = [
        doc.primitive(
            positions,
            indices,
            material,
            {"kind": "surface_face" if surface else "canopy" if height else "terrain"},
            uv=uv,
        )
    ]
    if surface:
        parts.extend(detail_surfaces.lines(doc, area, origin))
    if sides:
        faces = np.arange(0, len(sides), 4)[:, None] + [0, 1, 2, 0, 2, 3]
        colors = np.tile(
            [[0.38, 0.43, 0.32], [0.38, 0.43, 0.32], [1, 1, 1], [1, 1, 1]],
            (len(sides) // 4, 1),
        )
        parts.append(
            doc.primitive(
                sides,
                faces.reshape(-1, 3),
                doc.material("Planting edge", "#63894a"),
                {"kind": "edge"},
                colors=colors,
            )
        )
    name = area["label"] + " · " + area["path"]
    return doc.node(
        name,
        doc.mesh(name, parts),
        doc.position(origin),
        {
            "kind": "surface" if surface else "area" if height else "ground",
            **(
                {
                    "surface_kind": area["kind"],
                    "pattern": area["pattern"],
                    "datum": "relative_ground",
                }
                if surface
                else {}
            ),
            "drawing": area["drawing"],
            "path": area["path"],
            "site_id": area["drawing"] + "/" + area["path"],
            "height_m": None if surface else height,
            "geometry_state": "continuous_planting_display"
            if height
            else "relative_datum",
        },
    )


def add_ground(doc, layers, coverage=None):
    plan = (layers.get("annex") or {}).get("surfaces") or {}
    faces = plan.get("faces", [])
    if faces:
        detail_surfaces.fixture_ink(doc, layers)
    outlines = [a for a in layers["areas"] if a["kind"] == "site"]
    if not outlines:
        if faces:
            detail_surfaces.issue(doc, plan, None, _cap, coverage)
        return {"ground_state": "withheld_no_site_boundary"}
    valid(len(outlines) == 1)
    outline = outlines[0]
    outer = [pt for poly in outline["polygons"] for pt in poly[0]]
    require_budget(
        sum(len(r) for a in layers["areas"] for p in a["polygons"] for r in p) <= 250000
    )
    xs, ys = zip(*outer, strict=True)
    bounds = [min(xs), min(ys), max(xs), max(ys)]
    ids = {f["path"] for f in faces}
    image = _atlas(
        {
            **layers,
            "areas": [
                a
                for a in layers["areas"]
                if a["drawing"] != "base" or a["path"] not in ids
            ],
        },
        bounds,
    )
    material = doc.material(
        "CAD plan | ground cover"
        if faces
        else "CAD plan | ground cover + paving + water",
        roughness=0.92,
        image=image,
    )
    if faces:
        origin = (np.asarray(bounds[:2]) + bounds[2:]) / 2
        rest = detail_surfaces.cut(outline, faces, origin)
        if rest:
            _cap(doc, {**outline, "polygons": rest}, material, bounds, 0, origin=origin)
        detail_surfaces.issue(doc, plan, origin, _cap, coverage)
    else:
        _cap(doc, outline, material, bounds, 0)
    for area in layers["areas"]:
        if area["kind"] == "shrub" and (area["height_m"] or 0) > 0:
            _cap(doc, area, material, bounds, area["height_m"])
    return {
        "texture_bounds_xy_m": bounds,
        "texture_size_px": image.size,
        "uv_transform": "[(x-left)/(right-left), (top-y)/(top-bottom)]",
        "ground_state": "assumed_relative_0_m",
    }
