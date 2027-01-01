"""Reusable low-poly design symbols with measured placement and explicit assumptions."""

import math

import numpy as np

from .detail_mesh import Parts, srgb


def _lathe(
    parts, x, z, profile, segments, color, *, canopy=False, phase=0, axes=(1, 1)
):
    """Build a capped trunk or a softly irregular crown from (height,radius)."""
    rows, vertices, colors, faces = [], [], [], []
    for y, r in profile:
        ring = []
        for i in range(segments if r else 1):
            angle = math.tau * i / segments + phase
            wave = math.sin(4 * angle + 13 * y) * math.cos(7 * angle - 19 * y)
            radius = r * (1 + 0.13 * wave) if canopy else r
            ring.append(len(vertices))
            vertices.append(
                (
                    x + axes[0] * radius * math.cos(angle),
                    y,
                    z - axes[1] * radius * math.sin(angle),
                )
            )
            light = 0.67 + 0.4 * y + 0.1 * wave if canopy else 1
            colors.append(tuple(light * value for value in srgb(color)))
        if rows:
            below = rows[-1]
            for i in range(segments):
                j = (i + 1) % segments
                if len(below) > 1:
                    faces.append((below[i], below[j], ring[j % len(ring)]))
                if len(ring) > 1:
                    faces.append((below[i % len(below)], ring[j], ring[i]))
        rows.append(ring)
    parts.add(vertices, colors, faces)


def _round(
    parts, x, z, mid, height, radius, color, *, taper=1, segments=14, axes=(1, 1)
):
    bottom, top = mid - height / 2, mid + height / 2
    _lathe(
        parts,
        x,
        z,
        [(bottom, 0), (bottom, radius), (top, radius * taper), (top, 0)],
        segments,
        color,
        axes=axes,
    )


def _tree_mesh(doc, evergreen, trunk, bark, tone, phase):
    # Unit crown width and unit height. The tip is always at exactly
    # y=1; organic displacement acts horizontally only.
    parts = Parts()
    _round(parts, 0, 0, 0.24, 0.48, trunk, bark, taper=0.6, segments=8)
    if evergreen:
        for j, col in enumerate((tone, "#386844", "#4c7851")):
            radius = 0.5 * (1 - 0.22 * j)
            y = 0.42 + 0.195 * j
            h = 0.38 if j == 2 else 0.45
            low, high = y - h / 2, y + h / 2
            _lathe(
                parts,
                0,
                0,
                [(low, 0), (low + 0.015, radius), (y, 0.54 * radius), (high, 0)],
                12,
                col,
                canopy=True,
                phase=j,
            )
    else:

        def crown(x, z, y, h, w, tint, angle):
            lat = [
                (-0.5, 0),
                (-0.31, 0.405),
                (-0.05, 0.5),
                (0.28, 0.44),
                (0.43, 0.28),
                (0.5, 0),
            ]
            _lathe(
                parts,
                x,
                z,
                [(y + h * t, w * r) for t, r in lat],
                9,
                tint,
                canopy=True,
                phase=angle,
            )

        crown(0, 0, 0.68, 0.64, 0.83, tone, 0)
        for j in range(5):
            a = math.tau * j / 5
            crown(
                0.245 * math.sin(a),
                -0.245 * math.cos(a),
                0.59 + ((phase + j) % 4) * 0.049,
                0.39,
                0.5,
                tone if j % 2 else "#88a953",
                a,
            )
    return doc.mesh(
        "Evergreen" if evergreen else "Deciduous",
        [parts.primitive(doc, doc.material("Foliage + bark", roughness=0.95), "tree")],
    )


def _seed(identifier):
    h = 7
    for char in identifier:
        h = (h * 31 + ord(char)) & 0xFFFFFFFF
    return h


def trees(doc, layers):
    shared = {}
    held = []
    for tree in layers["trees"]:
        identifier = "primary/" + tree["path"]
        height = tree["height_m"]
        width = tree["width_m"] or tree["symbol_m"]
        if not (height and width and width > 0 and height > 0):
            held.append(tree)
            continue
        seed = _seed(identifier)
        evergreen = tree["habit"] == "evergreen"
        palette = (
            ("#28624c", "#346843", "#25584d", "#426f44")
            if evergreen
            else ("#62944b", "#63944f", "#739844", "#8aab56", "#487c40", "#95ad56")
        )
        key = (
            evergreen,
            min(0.24 / width, 0.125) / 2,
            ("#846d53", "#70583d", "#584c39")[seed % 3],
            palette[seed % len(palette)],
            0 if evergreen else seed % 4,
        )
        if key not in shared:
            shared[key] = _tree_mesh(doc, *key)
        doc.node(
            tree["species"] + " · " + tree["path"],
            shared[key],
            doc.position(tree["xy"]),
            {
                **tree,
                "kind": "tree",
                "drawing": "primary",
                "site_id": identifier,
                "handle": tree["path"].rsplit("/", 1)[-1].split("[")[0],
                "width_source": "schedule"
                if tree["width_m"]
                else "symbol_diameter_assumed",
                "shape_state": "assumed",
            },
            yaw=seed,
            scale=[width, height, width],
        )
    return held


def _fixture_mesh(doc, kind, w, d, reflected, members):
    # Local +v in plan maps to -Z. Respect mirroring without passing a
    # negative node scale through loaders with different culling behaviour.
    parts = Parts()
    wood, metal = "#ba8153", "#424f50"
    if kind == "table":
        _round(parts, 0, 0, 0.4, 0.8, 0.09, metal)
        _round(parts, 0, 0, 0.82, 0.1, 0.26, wood, axes=(w, d))
        for j in range(4):
            a = math.tau * j / 4
            x, z = 0.4 * w * math.sin(a), -0.4 * d * math.cos(a)
            _round(parts, x, z, 0.41, 0.12, 0.095, wood, axes=(w, d))
            _round(parts, x, z, 0.19, 0.38, 0.05, metal)
    elif kind == "bench":
        parts.box((0, 0.46, 0), (w, 0.11, d), wood)
        parts.box((0, 0.68, -d * 0.43), (w, 0.41, 0.08), wood)
        for sign in [-1, 1]:
            parts.box((sign * w * 0.37, 0.21, 0), (0.09, 0.42, d * 0.8), metal)
    elif kind == "pergola":
        for role, (u, v, height), (length, span, thickness) in members:
            parts.box(
                (u, height, -v),
                (length, thickness, span),
                wood if role == "roof" else metal,
            )
    elif kind == "recycle":
        for i in [-1, 1]:
            for j in [-1, 1]:
                parts.box((i * w * 0.41, 1.22, j * d * 0.41), (0.13, 2.44, 0.13), metal)
        parts.box((0, 2.5, 0), (w, 0.12, d), "#78878a")
        parts.box((0, 0.6, 0), (w * 0.82, 1.2, d * 0.7), "#9da5a2")
    else:
        raise ValueError("UNSUPPORTED_FURNITURE")
    basis = np.diag([1, 1, -1 if reflected else 1])
    return doc.mesh(
        kind,
        [parts.primitive(doc, doc.material("Outdoor furniture"), kind, basis=basis)],
    )


def fixtures(doc, layers):
    shared = {}
    for item in layers["fixtures"]:
        kind = item["kind"]
        members = ()
        if kind == "pergola":
            # A dashed detail extent is not a deletion or a second model.
            canopy = item.get("canopy")
            if not canopy or not canopy.get("frame") or canopy["display"] != "assumed":
                continue
            members = tuple(
                (m["role"], tuple(m["centre"]), tuple(m["size"]))
                for m in canopy["members"]
            )
            if not members:
                continue
        elif item["inside_detail"] or kind not in ("table", "bench", "recycle"):
            continue
        key = (kind, item["width_m"], item["depth_m"], item["reflected"], members)
        if key not in shared:
            shared[key] = _fixture_mesh(doc, *key)
        attrs = {k: v for k, v in item.items() if k != "lines"}
        doc.node(
            item["label"] + " · " + item["path"],
            shared[key],
            doc.position(item["xy"]),
            {
                **attrs,
                "kind": "fixture",
                "fixture_kind": kind,
                "site_id": "base/" + item["path"],
                "drawing": "base",
                "shape_state": "assumed",
                "placement_state": "candidate" if kind == "recycle" else "symbol",
            },
            yaw=math.radians(item["angle_deg"]),
        )
