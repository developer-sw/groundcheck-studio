"""One interpretation of the factual interval, measured height and floor assumption."""

from .store import finite

TOLERANCE_M = 1e-6


def resolve_building(entity):
    """Resolve without writing derived dimensions back into the pinned scene.

    The display plane is deliberately absent here. A physical height does not
    establish a site elevation, and a floor label does not establish a height.
    """
    props = {p["key"]: p for p in entity["properties"]}
    refs = dict.fromkeys(entity["evidence_ids"])

    def measure(key, unit="m"):
        prop = props.get(key, {})
        value = prop.get("value")
        if (
            prop.get("state") in ("known", "assumed")
            and prop.get("unit") == unit
            and type(value) in (int, float)
            and finite(value)
        ):
            refs.update(dict.fromkeys(prop["evidence_ids"]))
            return value, prop["state"]
        return None, "unknown"

    heights = []
    height, state = measure("height_m")
    if height is not None and height >= 0:
        heights.append((height, state, "height_m"))

    base, base_state = measure("base_elevation_m")
    v = entity["vertical"]
    lo, hi = v["z_min_m"], v["z_max_m"]
    base_conflict = False
    if v["status"] in ("known", "assumed") and lo is not None and hi is not None:
        if base is not None and abs(base - lo) > TOLERANCE_M:
            base, base_state = None, "unknown"
            base_conflict = True
        elif base_state != "known" or v["status"] == "known":
            base, base_state = lo, v["status"]
        if hi >= lo and finite(hi - lo):
            heights.append((hi - lo, v["status"], "vertical"))

    count, _ = measure("floor_count", "count")
    storey, _ = measure("floor_height_m")
    if (
        count is not None
        and count > 0
        and int(count) == count
        and storey is not None
        and storey > 0
        and finite(count * storey)
    ):
        heights.append((count * storey, "assumed", "floors"))

    values = [h for h, _, _ in heights]
    conflict = base_conflict or (
        bool(values) and max(values) - min(values) > TOLERANCE_M
    )
    if conflict or not heights:
        height, state, source = None, "unknown", "conflict" if conflict else "unknown"
    else:
        # Prefer confirmed data when equal values have different provenance.
        height, state, source = min(heights, key=lambda h: h[1] != "known")
    return {
        "height_m": height,
        "height_state": state,
        "base_m": base,
        "base_state": base_state,
        "source": source,
        "evidence_ids": list(refs),
        "conflict": conflict,
    }
