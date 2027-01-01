"""Static close-detail counterpart of Studio's Facades.partsFor.

A continuous parent contains trims and glazed panes. Identical structural
floors are child nodes pointing at one mesh per clipped support. No LOD,
camera or temporary finish flags participate in these placement decisions.
"""

import math
from itertools import pairwise

import numpy as np

from .detail_mesh import Parts, require_budget, valid

INK = "#293c44"
METAL = "#526468"
IVORY = "#ede9de"
GLASS = ("#58788a", "#466575", "#69888f", "#3c566b", "#58717b")


def displayed(piece, withheld):
    # Match FacadeWorkspace.canFit. A tiny residual support must not be
    # expanded across a corner or assigned the neighbouring storey height.
    return (
        piece["end_m"] - piece["start_m"] >= 0.72
        and piece["floor_height_m"] >= 1.8
        and piece["floors"] > withheld
    )


def _stops(band, piece, width):
    knots = band["breaks_m"] or [
        f * band["source_width_m"] for f in (0.225, 0.52, 0.775)
    ]
    result = [0]
    for station in knots:
        x = (station - piece["start_m"]) * width / (piece["end_m"] - piece["start_m"])
        if x - result[-1] >= 0.72 and width - x >= 0.72:
            result.append(x)
    return [*result, width]


def _piece(doc, band, piece, withheld, pivot):
    (ax, ay), (bx, by) = piece["wall"]
    width = math.dist((ax, ay), (bx, by))
    nx, ny = piece["normal"]
    valid(width >= 0.71 and abs(math.hypot(nx, ny) - 1) < 1e-6)
    ux, uy = (bx - ax) / width, (by - ay) / width
    valid(abs(nx * ux + ny * uy) < 1e-6)
    # Define all solids in the local tangent/up/outward frame. Mirrored
    # occurrences are handled by reversing triangle winding in Parts.
    basis = np.array([[ux, 0, nx], [0, 1, 0], [-uy, 0, -ny]])
    h = piece["floor_height_m"]
    full = (piece["floors"] - withheld) * h
    offset = np.array([ax - pivot[0], piece["base_m"] + withheld * h, pivot[1] - ay])
    trim, frame, glass, rail = Parts(), Parts(), Parts(), Parts()

    def box(batch, x, y, w, t, depth, back, color):
        if w < 0.001 or t < 0.001:
            return
        batch.box((x, y, back + depth / 2), (w, t, depth), color)

    for side in (0, width):
        box(
            trim,
            0.12 if side == 0 else width - 0.12,
            full / 2,
            0.176,
            full,
            0.155,
            0.001,
            "#c5bfb1",
        )
        box(
            trim,
            0.148 if side == 0 else width - 0.148,
            full / 2,
            0.035,
            full,
            0.032,
            0.156,
            IVORY,
        )
    box(trim, width / 2, full - 0.09, width - 0.04, 0.18, 0.217, 0.001, IVORY)
    head = 0.86 * h
    for j, (a, b) in enumerate(pairwise(_stops(band, piece, width)), 1):
        span = b - a
        premium = span > 3.05 and h >= 2.4
        margin = min(0.29 * span, 0.38 if premium else 0.31)
        w = span - 2 * margin
        u = (a + b) / 2
        sill = h * (0.148 if premium else 0.286)
        clear, center = head - sill, (head + sill) / 2
        if j > 1:
            box(
                trim,
                a,
                full / 2,
                0.28,
                full,
                0.15,
                0.001,
                "#b4ab9c" if band["breaks_m"] else "#b7bfc1",
            )
            box(trim, a - 0.087, full / 2, 0.048, full, 0.036, 0.151, "#eee9dc")
        # Repeated joints, sills and mullions share the local storey mesh.
        box(frame, u, 0.042, span - 0.3, 0.026, 0.009, 0.001, "#847f79")
        box(
            frame,
            u,
            sill / 2 + 0.041,
            w,
            max(0.02, sill - 0.135),
            0.071,
            0.001,
            "#606e73" if premium else "#d4ccbd",
        )
        box(frame, u, sill - 0.055, w + 0.09, 0.064, 0.195, 0.001, IVORY)
        box(frame, u, head + 0.038, w + 0.16, 0.067, 0.18, 0.001, IVORY)
        if not premium:
            box(frame, u, sill * 0.5, w, 0.023, 0.009, 0.073, "#988f81")
        box(frame, u, center, w + 0.05, clear + 0.05, 0.025, 0.003, INK)
        count = max(1, math.floor(w / 1.38 + 0.5))
        pane = w / count
        for k in range(count):
            x = a + margin + (k + 0.5) * pane
            if k:
                box(frame, x - pane / 2, center, 0.05, clear, 0.074, 0.029, METAL)
            box(
                frame, x, center - clear * 0.205, pane - 0.054, 0.032, 0.041, 0.054, INK
            )
            box(
                frame,
                x - pane / 2 + 0.039,
                center,
                0.024,
                clear - 0.08,
                0.03,
                0.054,
                "#344851",
            )
            for i in range(withheld, piece["floors"]):
                tone = (
                    "#a8aaa0"
                    if (i * 11 + j * 17 + k * 3) % 19 == 3
                    else GLASS[(i * 7 + j * 3) % len(GLASS)]
                )
                box(
                    glass,
                    x,
                    (i - withheld) * h + center,
                    pane - 0.052,
                    clear - 0.084,
                    0.024,
                    0.029,
                    tone,
                )
        for sign in (-1, 1):
            box(frame, u + sign * w / 2, center, 0.064, clear + 0.1, 0.129, 0.029, INK)
            box(
                frame,
                u,
                center + sign * clear / 2,
                w - 0.064,
                0.074,
                0.103,
                0.029,
                METAL,
            )
            box(
                frame,
                u + sign * (w / 2 + 0.091),
                center,
                0.12,
                clear + 0.04,
                0.169,
                0.002,
                "#dedbd1",
            )
        if not premium:
            continue
        low, high = sill + 0.05, min(1.23, center + 0.28)
        if high - low < 0.04:
            continue
        length = w + 0.12
        box(rail, u, high, length, 0.058, 0.066, 0.296, "#435156")
        box(rail, u, low, length, 0.036, 0.048, 0.305, INK)
        columns = math.ceil(length / 0.158)
        for k in range(columns + 1):
            post = k % 7 == 0 or k == columns
            x = u + (k / columns - 0.5) * (length - 0.04)
            box(
                rail,
                x,
                (high + low) / 2,
                0.031 if post else 0.017,
                high - low - 0.035,
                0.041 if post else 0.018,
                0.308,
                INK if post else METAL,
            )
        for sign in (-1, 1):
            x = u + sign * (length / 2 - 0.023)
            box(rail, x, high, 0.046, 0.048, 0.293, 0.003, "#435156")
            box(rail, x, low, 0.043, 0.036, 0.302, 0.003, INK)

    main, repeated = [], []
    for parts, kind, material in [
        (trim, "trim", doc.material("Facade | render")),
        (
            glass,
            "glass",
            doc.material("Facade | tinted glass", roughness=0.32, metal=0.17),
        ),
        (frame, "frame", doc.material("Facade | metal + stone", roughness=0.78)),
        (rail, "rail", doc.material("Facade | rail", roughness=0.64, metal=0.12)),
    ]:
        if not parts.vertices:
            continue
        fixed = parts in (glass, trim)
        if parts is glass:
            # Bake a horizon tint into an opaque pane. No transmission,
            # external environment map or custom shader is required.
            ramp = np.array(
                [
                    (0.43, 0, 0, 0),
                    (0.47, 0, 0, 0),
                    (1.34, 0.077, 0.11, 0.135),
                    (1.27, 0.062, 0.089, 0.11),
                ]
                * 2
            )
            colors = np.array(parts.colors).reshape(-1, 8, 3)
            parts.colors = (colors * ramp[:, :1] + ramp[:, 1:]).reshape(-1, 3)
        if fixed:
            parts.vertices = np.asarray(parts.vertices) + offset @ basis
        group = main if fixed else repeated
        group.append(
            parts.primitive(
                doc, material, kind, basis=basis, piece_id=piece["piece_id"]
            )
        )
    return main, doc.mesh(piece["piece_id"], repeated), offset


def _storey(stack, index):
    if not stack:
        return {}
    level = stack["levels"][index]
    valid(level["floor"] == index + 1 and level["display"] == "assumed")
    return {
        "storey_id": level["id"],
        "bottom_m": level["bottom_m"],
        "top_m": level["top_m"],
        "source_path_id": stack["path_id"],
        "hand": stack["hand"],
    }


def add_facades(doc, rows, buildings, *, stacks=None):
    warnings = []
    cost = 0
    for row in rows:
        entity = buildings.get(row["entity_id"])
        if not entity:
            continue
        withheld = max([0, *(v["withheld_floors"] for v in row.get("pilotis", []))])
        common = {"entity_id": entity["entity_id"], "building": entity["label"]}
        held = []
        for band in row["bands"]:
            pieces = [
                {**p, "displayed": displayed(p, withheld)} for p in band["pieces"]
            ]
            visible = [p for p in pieces if p["displayed"]]
            if not visible:
                held.append({**band, "pieces": pieces})
                continue
            pivot = visible[0]["wall"][0]
            primitives, floors = [], []
            for piece in visible:
                runs = max(4, len(band["breaks_m"]) + 1)
                cost += (piece["floors"] - withheld) * (
                    piece["end_m"] - piece["start_m"] + runs * 2
                )
                require_budget(cost <= 32000)
                parts, mesh, offset = _piece(doc, band, piece, withheld, pivot)
                primitives.extend(parts)
                floors.append((piece, mesh, offset))
            name = entity["label"] + " · " + band["handle"]
            parent = doc.node(
                name,
                doc.mesh(name, primitives),
                doc.position(pivot),
                {
                    **common,
                    **band,
                    "kind": "facade",
                    "pieces": pieces,
                    "withheld_floors": withheld,
                    "finish_state": "assumed",
                },
            )
            for piece, mesh, offset in floors:
                stack = (stacks or {}).get(
                    (entity["entity_id"], band["band_id"], piece["piece_id"])
                )
                for i in range(withheld, piece["floors"]):
                    position = offset.tolist()
                    position[1] += (i - withheld) * piece["floor_height_m"]
                    doc.node(
                        name + " · " + str(i + 1) + "F",
                        mesh,
                        position,
                        {
                            **common,
                            "kind": "facade_floor",
                            "band_id": band["band_id"],
                            "piece_id": piece["piece_id"],
                            "floor": i + 1,
                            **_storey(stack, i),
                        },
                        parent=parent,
                    )
        warnings.append(
            {
                **common,
                "held": held,
                "warnings": row.get("warnings", []),
                "pilotis": row.get("pilotis", []),
            }
        )
    doc.scene["extras"]["facade_review"] = warnings
