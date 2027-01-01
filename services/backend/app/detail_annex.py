"""Plan-only detail primitives. Keep all occurrences and their DWG lineage."""

import hashlib
import io
import math
import os
from collections import defaultdict
from functools import lru_cache
from itertools import pairwise
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from shapely import constrained_delaunay_triangles, get_coordinates, orient_polygons
from shapely.geometry import Polygon

from .annex_ink import key
from .detail_equipment import add_equipment
from .detail_mesh import require_budget, valid
from .detail_street import add_street
from .exterior_geometry import DISPLAY_M
from .height_zones import TRANSFER_EPS_M

TINT = {
    "outline": "#643a28",
    "rim": "#83582c",
    "hatch": "#b57844",
    "axis": "#8a6570",
    "open": "#664539",
    "approach": "#495e64",
    "plant": "#266958",
    "direction": "#99360f",
    "repeat": "#295f78",
    "enclosure": "#553823",
    "diagonal": "#ad6638",
    "flank": "#706050",
    "detail": "#674627",
    "placed": "#394e5b",
}


@lru_cache(maxsize=1)
def _font_file():
    # Same packaged substitute as the Korean PDF. Never open a style path
    # supplied by the drawing. Pin the exact bytes used by this process.
    path = (
        Path(os.environ["WINDIR"]) / "Fonts" / "NanumGothic.ttf"
        if os.name == "nt"
        else Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf")
    )
    try:
        return path.read_bytes()
    except OSError:
        return None


def appearance():
    font = _font_file()
    return {
        "edition": "annex-paint/9",
        "font_sha256": hashlib.sha256(font).hexdigest() if font else None,
    }


def _paint(doc, name, color, *, image=None, opacity=1.0):
    # Draw ink in the transparent pass, after the opaque ground. Neither
    # the issued positions nor the site datum inherit the viewport offset.
    i = doc.material("Plan | " + name, color, image=image)
    mat = doc.doc["materials"][i]
    mat["alphaMode"] = "BLEND"
    mat["pbrMetallicRoughness"]["baseColorFactor"][3] = opacity
    return i


def _lettering(doc, item, local, font, cache):
    """A separate non-physical decal. The drawing's string and anchors
    remain in the evidence even if the substitute face is unavailable."""
    if font is None:
        return "font_unavailable"
    note = item["label"]
    box = note["extent"] or note["approximate_bounds"]
    if len(box) != 4:
        return "no_extent"
    text = note["text"].strip()
    if not text or len(text) > 64 or "\n" in text:
        return "unsupported_layout"
    if text not in cache:
        if len(cache) >= 128:
            return "texture_limit"
        left, top, right, bottom = font.getbbox(text, stroke_width=6)
        w, h = right - left + 6, bottom - top + 6
        if not (6 < w <= 4096 and 6 < h <= 512):
            return "unsupported_layout"
        img = Image.new("RGBA", (w, h))
        ImageDraw.Draw(img).text(
            (3 - left, 3 - top),
            text,
            font=font,
            fill="#44270e",
            stroke_width=6,
            stroke_fill="#fff5df",
        )
        img.thumbnail((1536, 192), Image.Resampling.LANCZOS)
        cache[text] = _paint(doc, f"substitute {len(cache)}", "#ffffff", image=img)
    xy = np.asarray(box) - local
    xyz = np.column_stack((xy[:, 0], np.zeros(4), -xy[:, 1]))
    floats = xyz.astype("<f4")
    if (
        np.linalg.norm(xyz - floats, axis=1).max() > TRANSFER_EPS_M
        or len(np.unique(floats, axis=0)) < 4
    ):
        return "extent_precision"
    face = np.array([[0, 1, 2], [0, 2, 3]])
    for points in (xyz, floats.astype(np.float64)):
        a, b, c = (points[col] for col in face.T)
        if not (np.cross(b - a, c - a)[:, 1] > 0).all():
            return "extent_orientation"
    return doc.primitive(
        xyz,
        face,
        cache[text],
        {
            "id": key(item),
            "kind": "annex_label",
            "display_only": True,
            "extent_kind": "alignment" if note["extent"] else "approximation",
        },
        uv=[[0, 1], [1, 1], [1, 0], [0, 0]],
    )


def _cap(doc, item, origin):
    ribbon = item.get("ribbon")
    points = ribbon["ring"] if ribbon else item["points"]
    # The ring builder closes its last edge. Two independently transformed
    # representations of the closing point can differ by roundoff. Only
    # suppress that implicit extra edge on a closed hatch cap. The source
    # path, each real segment (including sub-mm ones), and all metadata stay
    # untouched. Use the same boundary rule as the canvas triangulator.
    seam = math.dist(points[0], points[-1])
    implicit = not ribbon and len(points) >= 4 and seam <= 1e-10
    shape = Polygon(points[:-1] if implicit else points)
    valid(shape.is_valid and not shape.is_empty and shape.area > 0)
    triangles = orient_polygons(constrained_delaunay_triangles(shape))
    points = get_coordinates(triangles).reshape(-1, 4, 2)[:, :3].reshape(-1, 2)
    local = points - np.asarray(origin)
    xyz = np.column_stack((local[:, 0], np.zeros(len(points)), -local[:, 1]))
    valid(
        np.linalg.norm(xyz.astype("<f4") - xyz, axis=1).max() + DISPLAY_M
        <= TRANSFER_EPS_M
    )
    ink = (
        {"kind": "annex_ink", "id": key(item)}
        if ribbon
        else {
            "kind": "annex_hatch",
            "id": key(item),
            "cap_seam_m": seam if implicit else 0,
        }
    )
    material = (
        _paint(doc, "width " + item["category"], TINT.get(item["category"], "#374451"))
        if ribbon
        else _paint(doc, "hatch face", "#eed1a5", opacity=0.66)
    )
    return doc.primitive(
        xyz,
        np.arange(len(xyz)).reshape(-1, 3),
        material,
        ink,
    )


def add_annex(doc, plan):
    """A common origin, with small local tiles for endpoint precision.

    Ranges address *occurrences*, including equal and reversed pairs. Never
    implicitly connect the end of a polyline to its start. Caption planes
    are explicitly marked substitutes, separate from survey geometry.
    """
    groups = defaultdict(list)
    cache, withheld = {}, {}
    font = None
    if any("label" in item for item in plan["items"]) and (data := _font_file()):
        font = ImageFont.truetype(io.BytesIO(data), size=124)
    for item in plan["items"]:
        p = item["points"][0]
        tile = tuple(math.floor(v / 4) * 4 + 2 for v in p)
        groups[tile].append(item)
    for origin, items in groups.items():
        primitives = []
        paths = defaultdict(list)
        decals = []
        for item in items:
            if "label" in item:
                note = _lettering(doc, item, origin, font, cache)
                if isinstance(note, str):
                    withheld[key(item)] = note
                else:
                    decals.append(note)
                continue
            if "ribbon" in item or (
                "hatch" in item and item["source"]["closed"] and "area_m2" in item
            ):
                primitives.append(_cap(doc, item, origin))
            paths[item["category"]].append(item)
        for category, group in paths.items():
            vertices, ranges = [], []
            for item in group:
                offset = len(vertices) // 2
                skipped = []
                for index, (a, b) in enumerate(pairwise(item["points"])):
                    if a == b:
                        skipped.append(index)
                    else:
                        vertices.extend([a, b])
                count = len(vertices) // 2 - offset
                strokes = item.get("hatch", {}).get("strokes", [])
                for a, b in strokes:
                    vertices.extend([a, b])
                ranges.append(
                    {
                        "id": key(item),
                        "start": offset,
                        "count": count,
                        "pattern": len(strokes),
                        "zero_chords": skipped,
                    }
                )
            if not vertices:
                continue
            require_budget(len(vertices) <= 500000)
            xy = np.asarray(vertices) - np.asarray(origin)
            xyz = np.column_stack((xy[:, 0], np.zeros(len(xy)), -xy[:, 1]))
            stored = xyz.astype("<f4")
            valid(
                np.linalg.norm(stored - xyz, axis=1).max() + DISPLAY_M <= TRANSFER_EPS_M
            )
            valid((stored[::2] != stored[1::2]).any(axis=1).all())
            primitives.append(
                {
                    "mode": 1,
                    "attributes": {"POSITION": doc.attribute(stored, position=True)},
                    "indices": doc.attribute(np.arange(len(vertices)), index=True),
                    "material": _paint(doc, category, TINT.get(category, "#374451")),
                    "extras": {
                        "kind": "annex_lines",
                        "category": category,
                        "segments": ranges,
                    },
                }
            )
        primitives.extend(decals)
        if primitives:
            doc.node(
                "Annex plan",
                doc.mesh("Placed CAD paths", primitives),
                doc.position(origin),
                {"kind": "annex", "datum": "relative_ground"},
            )
    if "street" in plan:
        shared = {
            i["path"]
            for i in plan["items"]
            if i["drawing"] == "base" and "label" not in i
        }
        add_street(doc, plan["street"], _paint, shared)
    doc.scene["extras"]["site"]["annex"] = {
        **plan,
        **(
            {"equipment": add_equipment(doc, plan["equipment"])}
            if "equipment" in plan
            else {}
        ),
        "appearance": appearance(),
        "metadata_only": withheld,
        "interpretation": "Relative plan evidence. Substitute label glyphs and hatch tints are display aids only. No proven height, quantity, door width or assigned use. No display elevation applied.",
    }
