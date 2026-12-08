"""Dimension-driven rectangular facility footprints in the project's local metre frame."""

from math import dist, hypot, isclose, isfinite

from .store import Problem, finite

DIMENSIONS = {"length_m", "width_m"}


def dimensions(entity):
    values = {p["key"]: p for p in entity["properties"] if p["key"] in DIMENSIONS}
    result = []
    for key in ("length_m", "width_m"):
        prop = values.get(key)
        if (
            not prop
            or prop["unit"] != "m"
            or prop["state"] not in ("known", "assumed")
            or type(prop["value"]) not in (int, float)
            or not finite(prop["value"])
            or prop["value"] <= 0
        ):
            raise Problem(
                422,
                "INVALID_FOOTPRINT_DIMENSIONS",
                "A catalog rectangle requires positive length and width in metres.",
            )
        result.append(prop["value"])
    return result


def rectangle(geometry):
    """Read ordered length/width axes and centre; never infer a rectangle from a bounding box."""

    def invalid():
        return Problem(
            422,
            "INVALID_FOOTPRINT_GEOMETRY",
            "Expected one rectangular ring; edge 0 is length and edge 1 is width.",
        )

    if geometry["type"] != "polygon" or len(geometry["rings"]) != 1:
        raise invalid()
    ring = geometry["rings"][0]
    if len(ring) != 5 or ring[0] != ring[-1]:
        raise invalid()
    a, b, c, d, _ = ring
    length, width = dist(a, b), dist(b, c)
    if not all(isfinite(n) and n > 0 for n in (length, width)):
        raise invalid()
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    vx, vy = (c[0] - b[0]) / width, (c[1] - b[1]) / width
    # A rectangle has perpendicular adjacent edges and matching opposite vectors.
    closure_error = hypot((b[0] - a[0]) + (d[0] - c[0]), (b[1] - a[1]) + (d[1] - c[1]))
    if abs(ux * vx + uy * vy) > 1e-8 or closure_error > min(length, width) * 1e-8:
        raise invalid()
    orientation = 1 if ux * vy - uy * vx > 0 else -1
    center = (a[0] / 2 + c[0] / 2, a[1] / 2 + c[1] / 2)
    return center, (ux, uy), (-uy * orientation, ux * orientation), (length, width)


def validate(entity):
    if entity["kind"] != "facility" or not entity["catalog_item_id"]:
        raise Problem(
            422,
            "INVALID_FOOTPRINT_GEOMETRY",
            "Only a catalog facility can use a generated rectangle.",
        )
    *_, actual = rectangle(entity["geometry"])
    if not all(isclose(n, m, rel_tol=1e-8) for n, m in zip(dimensions(entity), actual)):
        raise Problem(
            422,
            "FOOTPRINT_DIMENSION_MISMATCH",
            "Ring edge lengths do not match the stored length and width.",
        )


def resize(entity):
    center, along, across, actual = rectangle(entity["geometry"])
    length, width = dimensions(entity)
    if (length, width) == actual:
        return
    ring = []
    for sign_l, sign_w in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        point = [
            center[i] + sign_l * (length / 2) * along[i] + sign_w * (width / 2) * across[i]
            for i in range(2)
        ]
        if not all(isfinite(n) for n in point):
            raise Problem(422, "INVALID_GEOMETRY", "Resized coordinates exceed the local frame.")
        ring.append(point)
    entity["geometry"] = {"type": "polygon", "rings": [[*ring, ring[0].copy()]]}
    validate(entity)


def drives_geometry(db, project, base_revision, entity):
    mode = entity.get("footprint_mode")
    if mode is not None:
        return mode == "catalog_rectangle"
    if (
        entity["kind"] != "facility"
        or not entity["catalog_item_id"]
        or entity["geometry"]["type"] != "polygon"
    ):
        return False
    # Older Studio placements lacked the discriminator. Look up the *committed*
    # placing command on this scene's ancestry and its pinned catalog. A study
    # branch can inherit the placement without repeating the original event.
    # A rectangle in source data alone
    # says nothing about where it came from. This runs only on affected objects.
    row = db.execute(
        """
        WITH RECURSIVE ancestry(id) AS (
            VALUES (%s::text) UNION SELECT s.parent_revision_id FROM scenes s JOIN ancestry a ON s.scene_revision_id=a.id
            WHERE s.project_id=%s AND s.parent_revision_id IS NOT NULL)
        SELECT cmd->'entity' AS placed, item FROM events e JOIN change_sets cs USING(project_id,change_set_id)
          JOIN contexts applied ON applied.project_id=e.project_id AND applied.review_context_id=e.review_context_id
          JOIN ancestry a ON a.id=applied.scene_revision_id
          JOIN contexts ctx ON ctx.project_id=cs.project_id AND ctx.review_context_id=cs.base_review_context_id
          JOIN catalogs cv ON cv.project_id=ctx.project_id AND cv.id=ctx.catalog_version_id
          CROSS JOIN LATERAL jsonb_array_elements(cs.document->'commands') cmd
          CROSS JOIN LATERAL jsonb_array_elements(cv.document->'items') item
         WHERE e.project_id=%s AND cs.document->>'origin'='manual'
           AND cs.document->>'reason'='카탈로그 항목 배치' AND cmd->>'type'='add_entity'
           AND cmd->'entity'->>'entity_id'=%s AND item->>'catalog_item_id'=cmd->'entity'->>'catalog_item_id'
         ORDER BY e.sequence LIMIT 1
    """,
        (base_revision, project, project, entity["entity_id"]),
    ).fetchone()
    if not row:
        return False
    placed, item = row["placed"], row["item"]
    if (
        "footprint_mode" in placed
        or item["kind"] != "facility"
        or placed["properties"] != item["properties"]
        or placed["catalog_item_id"] != entity["catalog_item_id"]
    ):
        return False
    try:
        validate(placed)
    except Problem:
        return False
    return True


def check_reviewed_dimensions(db, project, change, candidate):
    # A preview made by an older server may still carry the old shape alongside
    # a new width. Its signature remains authentic, but it requires a fresh preview.
    resized = {
        cmd["entity_id"]
        for cmd in change["commands"]
        if cmd["type"] == "set_property" and cmd["property"]["key"] in DIMENSIONS
    }
    for entity in candidate["entities"]:
        if entity["entity_id"] in resized and drives_geometry(
            db, project, change["base_scene_revision_id"], entity
        ):
            try:
                validate(entity)
            except Problem as exc:
                raise Problem(
                    409, "STALE_PREVIEW", "Create a new preview with the resized footprint."
                ) from exc
