"""Bounded deterministic neighbourhood search on the project's pinned metre frame."""

import math
import random
from collections import defaultdict
from time import monotonic

from shapely.affinity import translate
from shapely.geometry import box, shape
from shapely.ops import unary_union
from shapely.strtree import STRtree

from . import spatial_rules
from .cad_registration import (
    REGISTRATION_INPUT,
    CadRegistration,
    cad_scene,
    display_only,
)
from .physical_common import geojson
from .physical_sun import length_input
from .requirement_conflicts import action, infer_operator
from .store import Problem, digest, read_one

VERSION = "groundcheck.layout-search/1.0"
PROFILES = ("minimal_change", "green_shade", "walk_access")
MOVABLE = {"tree", "shrub", "facility", "path", "planting_area", "lawn"}
MAX_SEARCH_OBJECTS = 48


def geometry(entity):
    return shape(geojson(entity["geometry"]))


def work_region(body, entities):
    """Intersect the requested metre window with the immutable base polygon, including holes."""
    viewport = box(*body["work_area"])
    region_id = body.get("work_area_entity_id")
    if not region_id:
        return viewport
    if region_id not in entities:
        raise Problem(
            422, "CROSS_PROJECT_REFERENCE", "Select a work region from the pinned base scene."
        )
    entity = entities[region_id]
    if entity["geometry"]["type"] != "polygon":
        raise Problem(422, "INVALID_WORK_AREA", "Select a polygon for the work region.")
    area = geometry(entity)
    if area.is_empty or not area.is_valid:
        raise Problem(
            422, "INVALID_WORK_AREA", "Review the selected polygon before generating alternatives."
        )
    result = viewport.intersection(area)
    if result.area == 0:
        raise Problem(
            422,
            "INVALID_WORK_AREA",
            "The metre window must overlap the interior of the selected polygon.",
        )
    return result


def footprint(entity):
    geom = geometry(entity)
    if entity["kind"] == "tree" and geom.geom_type == "Point":
        radius, _, _ = length_input(entity, "canopy_radius_m")
        if radius is not None:
            return geom.buffer(radius, quad_segs=32)
    if entity["kind"] == "path":
        width = spatial_rules.metric(spatial_rules.prop(entity, "width_m"), "m")
        if width is not None and width > 0:
            return geom.buffer(width / 2, cap_style=2)
    return geom


def retained_ids(requirements):
    return {
        eid
        for req in requirements["requirements"]
        if req["status"] == "accepted" and req["strength"] == "hard" and action(req) == "유지"
        for eid in req["scope_entity_ids"]
    }


def registered_site(objects, ids, registration):
    borders = [e for e in objects if e["kind"] == "site_boundary"]
    if (
        not borders
        or registration
        and registration.needs_controls([*ids, *(e["entity_id"] for e in borders)])
    ):
        return None
    return unary_union([geometry(e) for e in borders])


def validate_scope(db, project, body, base_scene, candidate_scene, *, requirement_set=None):
    """Verify final scene content as well as input commands on creation and edit."""
    old = {e["entity_id"]: e for e in base_scene["entities"]}
    new = {e["entity_id"]: e for e in candidate_scene["entities"]}
    allowed = set(body["movable_entity_ids"]) - set(body["locked_entity_ids"])
    region_id = body.get("work_area_entity_id")
    allowed.discard(region_id)
    if requirement_set:
        allowed -= retained_ids(requirement_set)
    region = work_region(body, old)
    registration = None
    if cad_scene(base_scene):
        ctx = read_one(db, "contexts", "review_context_id", project, body["review_context_id"])
        registration = CadRegistration(db, project, ctx, base_scene)
    if old.keys() != new.keys():
        raise Problem(
            422, "GENERATION_SCOPE", "Only edits of existing selected objects are allowed."
        )
    for eid, before in old.items():
        after = new[eid]
        if before == after:
            continue
        if (
            eid not in allowed
            or before["locked"]
            or display_only(before)
            or before["kind"] not in MOVABLE
        ):
            raise Problem(422, "GENERATION_SCOPE", "A fixed object or background would change.")
        if region_id and registration and registration.needs_controls((region_id, eid)):
            raise Problem(422, "GENERATION_SCOPE", REGISTRATION_INPUT)
        for key in before.keys() | after.keys():
            if key not in {"geometry", "properties"} and before.get(key) != after.get(key):
                raise Problem(
                    422, "GENERATION_SCOPE", "Object identity, sources and lock must be preserved."
                )
        for key in ("unit_price", "soil_depth_m"):
            if spatial_rules.prop(before, key) != spatial_rules.prop(after, key):
                raise Problem(
                    422,
                    "GENERATION_SCOPE",
                    "Prices and surveyed soil conditions belong to the pinned inputs.",
                )
        a, b = footprint(before), footprint(after)
        site = registered_site(old.values(), [eid], registration)
        if not region.covers(a) or not region.covers(b):
            raise Problem(
                422, "GENERATION_SCOPE", "The object's full extent must remain in the work area."
            )
        if site is not None and not site.covers(b):
            raise Problem(422, "GENERATION_BOUNDARY", "The candidate crosses the site's boundary.")
        if geometry(before).hausdorff_distance(geometry(after)) > body["search_radius_m"] + 1e-8:
            raise Problem(
                422, "GENERATION_RADIUS", "The object exceeds the requested search radius."
            )


def _property(entity, key, value, refs, requirements):
    return {
        "type": "set_property",
        "entity_id": entity["entity_id"],
        "requirement_ids": sorted(requirements),
        "property": {
            "key": key,
            "unit": "m",
            "value": value,
            "state": "known",
            "evidence_ids": sorted(refs),
        },
    }


def design_key(value):
    """Canonical metre properties in SceneEntity may be constrained in millimetres."""
    key = value.get("key", "").removeprefix("min_").removeprefix("max_")
    if value.get("unit") in {"m", "mm"}:
        return key.removesuffix("_mm").removesuffix("_m") + "_m"
    return key


def design_bound(value, operator):
    # Strict bounds need a representable interior design value. Search the
    # next whole millimetre, outside E07's floating-point comparison tolerance.
    from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

    millimetres = Decimal(str(value)) * 1000
    if operator == "gt":
        return float((millimetres.to_integral_value(rounding=ROUND_FLOOR) + 1) / 1000)
    if operator == "lt":
        return max(0.0, float((millimetres.to_integral_value(rounding=ROUND_CEILING) - 1) / 1000))
    return value


def _repairs(db, project, docs, entities):
    """Produce corrections only for typed, versioned conditions, using the original evidence."""
    findings = spatial_rules.quick_findings(db, project, docs["context"], docs["scene"], entities)
    widths = defaultdict(list)
    for finding in findings:
        if (
            finding["evaluator_key"] == "path_width"
            and finding["enforcement"] == "hard"
            and finding["outcome"] == "fail"
            and finding["threshold_value"] is not None
        ):
            for eid in finding["entity_ids"]:
                widths[eid].append(finding)
    commands = []
    for eid, unmet in sorted(widths.items()):
        entity = entities.get(eid)
        if not entity:
            continue
        existing = spatial_rules.metric(spatial_rules.prop(entity, "width_m"), "m")
        if existing is None:
            continue
        # Pick the farthest violated bound. Full E07 rechecks all bounds on the proposed scene.
        target = max(unmet, key=lambda f: abs(f["threshold_value"] - existing))
        constraints = [
            (val, req["text"])
            for req in docs["requirement_set"]["requirements"]
            if req["requirement_id"] in target["requirement_ids"]
            for val in req["values"]
            if design_key(val) == "width_m"
        ] + [
            (spatial_rules.setting(rule, "min_width_m"), "")
            for rule in docs["rule_pack"]["rules"]
            if rule["rule_id"] == target["rule_id"]
        ]
        proposed = target["threshold_value"]
        for val, label in constraints:
            if spatial_rules.metric(val, "m") == target["threshold_value"]:
                op = val.get("operator") or infer_operator(val["key"], label)
                proposed = design_bound(target["threshold_value"], op)
                if proposed != target["threshold_value"]:
                    break
        sources = {
            source
            for req in docs["requirement_set"]["requirements"]
            if req["requirement_id"] in target["requirement_ids"]
            for source in spatial_rules.evidence(req)
        }
        sources.update(
            source
            for rule in docs["rule_pack"]["rules"]
            if rule["rule_id"] == target["rule_id"]
            for source in spatial_rules.evidence(rule)
        )
        commands.append(
            _property(
                entity,
                "width_m",
                proposed,
                sources,
                target["requirement_ids"],
            )
        )
    for req in docs["requirement_set"]["requirements"]:
        if req["status"] != "accepted" or req["strength"] != "hard":
            continue
        for value in req["values"]:
            key = design_key(value)
            if key == "width_m":
                continue
            for eid in sorted(req["scope_entity_ids"]):
                entity = entities.get(eid)
                if not entity:
                    continue
                current = spatial_rules.prop(entity, key)
                target = spatial_rules.metric(value, "m")
                actual = spatial_rules.metric(current, "m")
                op = value.get("operator") or infer_operator(value["key"], req["text"])
                if (
                    actual is not None
                    and target is not None
                    and not spatial_rules.COMPARE[op](actual, target)
                ):
                    commands.append(
                        _property(
                            entity,
                            key,
                            design_bound(target, op),
                            spatial_rules.evidence(req),
                            [req["requirement_id"]],
                        )
                    )
    return commands


def _linework(entities, kinds):
    geoms = [geometry(e) for e in entities if e["kind"] in kinds and not display_only(e)]
    return STRtree(geoms) if geoms else None


def _distance(index, geom):
    if index is None:
        return 0.0
    nearest = index.nearest(geom)
    return float(index.geometries[nearest].distance(geom))


def _crown_contribution(obj, neighbours, receiver, radius):
    """Potential contribution to unioned canopy, within this object's search neighbourhood."""
    crown, _, _ = length_input(obj, "canopy_radius_m")
    if obj["kind"] != "tree" or crown is None or receiver is None:
        return None
    sweep = geometry(obj).buffer(radius + crown)
    overlaps = []
    for other in neighbours:
        if other["kind"] != "tree" or other["entity_id"] == obj["entity_id"]:
            continue
        other_radius, _, _ = length_input(other, "canopy_radius_m")
        if other_radius is not None:
            other_location = geometry(other)
            if sweep.distance(other_location) <= other_radius:
                overlaps.append(other_location.buffer(other_radius, quad_segs=32))
    covered = unary_union(overlaps)

    def contribution(location):
        return location.buffer(crown, quad_segs=32).intersection(receiver).difference(covered).area

    return contribution


def _objective(profile, obj, compatible, site, analysis_profile, radius):
    """Rank by physical gain first, then distance. Metrics retain their own units."""
    eid = obj["entity_id"]
    by_id = {e["entity_id"]: e for e in compatible}
    if profile == "green_shade":
        green = _linework(compatible, {"planting_area", "lawn"})
        trees = _linework((e for e in compatible if e["entity_id"] != eid), {"tree", "shrub"})
        receiver_id = analysis_profile.get("solar", {}).get("receiver_entity_id")
        receiver = site
        if receiver_id:
            receiver = geometry(by_id[receiver_id]) if receiver_id in by_id else None
        canopy = _crown_contribution(obj, compatible, receiver, radius)

        def greenery(g):
            return (canopy(g) if canopy else 0.0, -_distance(green, g), _distance(trees, g))

        return greenery
    if profile == "walk_access":
        walk = _linework(compatible, {"path"})
        surfaces = {
            sid
            for route in analysis_profile.get("walk_routes", [])
            if eid in route["obstacle_entity_ids"]
            for sid in route["surface_entity_ids"]
            if sid in by_id
        }
        surface = (
            unary_union([geometry(by_id[sid]) for sid in sorted(surfaces)]) if surfaces else None
        )

        def accessibility(g):
            blocked = surface.intersection(g).area if surface is not None else 0.0
            distance = _distance(walk, g)
            proximity = (
                min(distance, radius) if obj["kind"] != "facility" else -abs(distance - radius / 2)
            )
            return (-blocked, proximity if walk is not None else 0.0)

        return accessibility
    return lambda g: (0.0,)


def _locations(
    profile, objects, entities, area, radius, rng, registration, analysis_profile, deadline
):
    """Rank discrete translations. Physical results and all rules are evaluated on actual previews."""
    if radius <= 0:
        return []
    positions = []
    for obj in objects:
        if monotonic() >= deadline:
            break
        if obj["kind"] not in {"tree", "shrub", "facility"}:
            continue
        geo, extent = geometry(obj), footprint(obj)
        if not area.covers(extent):
            continue
        eid = obj["entity_id"]
        compatible = [
            e
            for e in entities
            if not registration or not registration.needs_controls((eid, e["entity_id"]))
        ]
        site = registered_site(entities, [eid], registration)
        quality = _objective(profile, obj, compatible, site, analysis_profile, radius)

        initial, phase = quality(geo), rng.random() * math.tau
        for scale in (0.25, 0.5, 1):
            for direction in range(8):
                theta = phase + direction * math.tau / 8
                dx = round(radius * scale * math.cos(theta), 8)
                dy = round(radius * scale * math.sin(theta), 8)
                candidate = translate(geo, xoff=dx, yoff=dy)
                candidate_extent = translate(extent, xoff=dx, yoff=dy)
                if (
                    not area.covers(candidate_extent)
                    or site is not None
                    and not site.covers(candidate_extent)
                ):
                    continue
                if dx == 0 and dy == 0:
                    continue
                gain = tuple(
                    round(after - before, 9) for after, before in zip(quality(candidate), initial)
                )
                preference = int(profile == "green_shade" and obj["kind"] in {"tree", "shrub"})
                positions.append(
                    (
                        preference,
                        gain,
                        -math.hypot(dx, dy),
                        rng.random(),
                        {
                            "type": "translate_entity",
                            "entity_id": obj["entity_id"],
                            "delta_m": [dx, dy, 0],
                            "requirement_ids": [],
                        },
                    )
                )
    positions.sort(key=lambda row: row[:4], reverse=True)
    return [row[-1] for row in positions]


def plans(db, project, body, docs):
    deadline = monotonic() + body["time_limit_seconds"]
    by_id = {e["entity_id"]: e for e in docs["scene"]["entities"]}
    eligible = set(body["movable_entity_ids"]) - set(body["locked_entity_ids"])
    region_id = body.get("work_area_entity_id")
    eligible.discard(region_id)
    ordered = [
        by_id[eid]
        for eid in sorted(eligible)
        if eid in by_id
        and not by_id[eid]["locked"]
        and not display_only(by_id[eid])
        and by_id[eid]["kind"] in MOVABLE
    ]
    area = work_region(body, by_id)
    registration = (
        CadRegistration(db, project, docs["context"], docs["scene"])
        if cad_scene(docs["scene"])
        else None
    )
    unregistered = {
        e["entity_id"]
        for e in ordered
        if region_id and registration and registration.needs_controls((region_id, e["entity_id"]))
    }
    retained = retained_ids(docs["requirement_set"])
    ordered = [
        e
        for e in ordered
        if e["entity_id"] not in retained | unregistered and area.covers(footprint(e))
    ]
    active = {e["entity_id"]: e for e in ordered}
    required = _repairs(db, project, docs, active)
    options = []
    for option in body.get("property_options", []):
        eid, prop = option["entity_id"], option["property"]
        previous = spatial_rules.prop(active[eid], prop["key"]) if eid in active else None
        if previous is not None and (previous.get("value"), previous.get("unit")) != (
            prop["value"],
            prop["unit"],
        ):
            options.append(
                {"type": "set_property", "entity_id": eid, "property": prop, "requirement_ids": []}
            )
    profiles = body["objective_profile_ids"]
    if not profiles or set(profiles) - set(PROFILES):
        raise Problem(422, "GENERATION_OBJECTIVE", "Choose a supported objective profile.")
    search_objects = list(ordered)
    rng = random.Random(body["seed"])
    rng.shuffle(search_objects)
    search_objects = search_objects[:MAX_SEARCH_OBJECTS]
    streams = []
    for profile in profiles:
        moves = _locations(
            profile,
            search_objects,
            by_id.values(),
            area,
            body["search_radius_m"],
            random.Random(f"{body['seed']}:{profile}"),
            registration,
            docs["analysis_profile"],
            deadline,
        )
        sequences = []
        if profile == "minimal_change" and required:
            sequences.append(required)
        if options:
            for opt in options:
                same = (opt["entity_id"], opt["property"]["key"])
                sequences.append(
                    [c for c in required if (c["entity_id"], c["property"]["key"]) != same] + [opt]
                )
        if moves and profile != "minimal_change":
            sequences.append([*required, moves[0]])
            # Trial two distinct movers together. All interactions, including newly
            # created violations, are checked on the resulting joint preview.
            second = next((m for m in moves if m["entity_id"] != moves[0]["entity_id"]), None)
            if second is not None:
                sequences.append([*required, moves[0], second])
        sequences.extend([*required, move] for move in moves[: body["requested_count"] * 3])
        if required:
            sequences.append(required)
        streams.append(iter(sequences))
    result, seen = [], set()
    # Each requested profile gets a turn before a second candidate from the same profile.
    for _ in range(body["requested_count"] * 3 + len(options) + 2):
        for profile, stream in zip(profiles, streams):
            for commands in stream:
                # Two references may support the same specification. Evidence and
                # command order alone never distinguish spatial alternatives.
                signature = []
                for cmd in commands:
                    if cmd["type"] == "set_property":
                        prop = cmd["property"]
                        signature.append(
                            (cmd["entity_id"], prop["key"], prop["unit"], prop["value"])
                        )
                    else:
                        signature.append((cmd["entity_id"], "translation", *cmd["delta_m"]))
                key = digest(sorted(signature, key=lambda item: (item[0], item[1])))
                if key in seen:
                    continue
                seen.add(key)
                evidence = {
                    ev for cmd in commands for ev in cmd.get("property", {}).get("evidence_ids", [])
                }
                result.append(
                    {
                        "objective_profile_id": profile,
                        "commands": commands,
                        "evidence_ids": sorted(evidence),
                    }
                )
                break
        if len(result) >= body["requested_count"] * 3:
            break
    notes = []
    if unregistered:
        notes.append(
            f"작업 구역과 공통 좌표 정합 미확인 · 객체 {len(unregistered)}개 제외 · {REGISTRATION_INPUT}"
        )
    if monotonic() >= deadline:
        notes.append("작업의 탐색 시간 한도에 도달했습니다.")
    if not ordered:
        notes.append("작업 구역 안에 잠금·유지 조건을 만족하는 변경 가능 객체가 없습니다.")
    if len(ordered) > MAX_SEARCH_OBJECTS:
        notes.append(
            f"시드로 선택한 최대 {MAX_SEARCH_OBJECTS}개 객체에서 이동 후보를 탐색했습니다."
        )
    if not result and not notes:
        notes.append("지정한 반경·객체·규격 선택 안에서 서로 다른 배치를 생성할 수 없습니다.")
    return result, notes
