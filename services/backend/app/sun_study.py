"""Read-only analyses. Only approved scene entities and pinned CAD source paths are inputs."""

import math
from collections import OrderedDict
from functools import lru_cache
from threading import Lock

from shapely.errors import GEOSException

from . import site_review, site_verification, solar_clock
from .solar_geometry import SolarModel
from .store import Problem, checked, connect, digest

VERSION = "building-sun/1.0"
_cache = OrderedDict()
_models = OrderedDict()
_days = OrderedDict()
_lock = Lock()


def _reuse(cache, key, compute, pending):
    """Misses stay request-local until both snapshots have been reauthorized."""
    with _lock:
        if key in cache:
            cache.move_to_end(key)
            return cache[key]
    result = compute()
    pending.append((cache, key, result))
    return result


def _publish(pending):
    with _lock:
        for cache, key, result in pending:
            cache[key] = result
            cache.move_to_end(key)
            if len(cache) > 12:
                cache.popitem(last=False)


def locations(layers, requested):
    trees = {"primary/" + t["path"]: t["xy"] for t in layers["trees"]}
    right = {
        "planting/" + p["path"]: p["xy"]
        for d in layers["differences"]
        for p in d["right"]
    }
    trees.update(right)
    lookup = {
        **trees,
        **{
            "planting/" + t["match_path"]: t["match_xy"]
            for t in layers["trees"]
            if t["match_path"] and t["match_xy"]
        },
    }
    points = {}
    for item in requested:
        key, xy = item["key"], item["xy"]
        if key in points or (key.startswith("probe:") != (xy is not None)):
            raise ValueError("SOLAR_LOCATION")
        if xy is None:
            xy = lookup.get(key)
        if not xy or not all(math.isfinite(x) and abs(x) < 1e9 for x in xy):
            raise ValueError("SOLAR_LOCATION")
        points[key] = xy
    return trees, points


def rotation(matrix):
    a, b, _, c, d, _, *last = matrix
    if (
        last != [0, 0, 1]
        or not all(map(math.isfinite, matrix))
        or a * d - b * c <= 0
        or not (
            math.isclose(a, d, abs_tol=1e-13) and math.isclose(b, -c, abs_tol=1e-13)
        )
    ):
        raise ValueError("SOLAR_FRAME")
    return math.degrees(math.atan2(b, d))


@lru_cache(maxsize=16)
def daylight(day, latitude, longitude, timezone, north):
    return solar_clock.samples(day, latitude, longitude, timezone, north)


def angles(light, layers, matrix):
    turn = rotation(matrix)
    if light["mode"] == "fixed":
        return (light["azimuth_deg"] + turn) % 360, light["elevation_deg"], None, []
    north = light["north_deg"]
    if light["basis"] == "drawing":
        base = [
            b["cad_azimuth_deg"]
            for b in layers.get("bearings", [])
            if b["role"] == "base" and b["space"] == "model"
        ]
        if len(base) != 1 or abs(base[0] - north) > 1e-6:
            raise ValueError("SOLAR_NORTH")
        north = base[0]
    if light["basis"] == "axis" and north != 0:
        raise ValueError("SOLAR_NORTH")
    day, minute = light["day"], light["minute"]
    args = (light["latitude"], light["longitude"], light["timezone"], north)
    rows = daylight(day, *args)
    current = (
        rows[minute - 480]
        if 480 <= minute < 1080
        else solar_clock.position(day, minute, *args)
    )

    def direction(r):
        return (r["azimuth_deg"] + turn) % 360, r["elevation_deg"]

    return (
        *direction(current),
        current["true_azimuth_deg"],
        [direction(r) for r in rows],
    )


def _inputs(db, project, actor, request):
    ids = request["drawing_ids"]

    def load(rev, prefix=""):
        data = site_verification.capture(
            db,
            project,
            actor,
            rev,
            tuple(ids[1:]),
            request.get(prefix + "branch_id"),
            request.get(prefix + "review_context_id"),
            candidate=bool(prefix),
        )
        if [x[0] for x in data.files] != ids or data.calibration != request[
            "calibration_id"
        ]:
            raise ValueError("SOLAR_FRAME")
        # A geometry comparison may predate the first connection. Never
        # substitute unrelated drawings for a reference that has its own.
        if prefix and data.scope.basis:
            site_verification.require_assignment(
                data.scope.basis, data.records, data.calibration
            )
        elif prefix:
            # Geometry-only comparison. Never assume that the prior revision
            # adopted this site's drawings or approved positions.
            return data, {}
        moves = site_review.history(
            db,
            project,
            rev,
            ids[2],
            data.calibration,
            drawing_ids=ids,
            verified=data.scope.basis.get("verified", ()),
            adopted_only=True,
        )
        return data, site_review.positions(moves)

    data, positions = load(request["scene_revision_id"])
    ref = request["reference_revision_id"]
    other = None
    prior = {}
    if ref:
        other, prior = load(ref, "reference_")
        if data.files != other.files or data.matrix != other.matrix:
            raise ValueError("SOLAR_FRAME")
    return data, other, positions, prior


def _zones(model, entities):
    by_id = {e["entity_id"]: e for e in entities}
    result = []
    for z in model.zones:
        e = by_id[z.entity_id]
        zones = (e.get("height_zones") or {}).get("zones", [])
        evidence = next(
            (p["evidence_ids"] for p in zones if p["zone_id"] == z.zone_id), []
        )
        result.append(
            {
                "entity_id": z.entity_id,
                "zone_id": z.zone_id,
                "label": e["label"],
                "roof_m": z.roof_m,
                "rings": z.rings,
                "evidence_ids": list(dict.fromkeys(e["evidence_ids"] + evidence)),
            }
        )
    return result


def calculate(
    request,
    layers,
    matrix,
    entities,
    other,
    fingerprint,
    scope=None,
    pending=None,
    reference_layers=None,
):
    trees, points = locations(layers, request["locations"])
    site = [p for a in layers["areas"] if a["kind"] == "site" for p in a["polygons"]]
    az, el, true_az, samples = angles(request["light"], layers, matrix)
    if len(trees) > 10000 or any(
        sum(
            sum(len(r) for r in e["geometry"].get("rings", []))
            for e in group
            if e["kind"] == "building"
        )
        > 12000
        for group in [entities, other or []]
    ):
        raise ValueError("SOLAR_LIMIT")
    if pending is None:
        pending = []
    # Site and scene payloads are re-read before any lookup. Geometry does not
    # depend on the light, selected plants or which other revision is displayed.
    frame = [VERSION, scope, request["calibration_id"], matrix, site]
    rev = request["scene_revision_id"]
    ref = request["reference_revision_id"]
    current_key = digest([frame, rev, entities])
    reference_key = digest([frame, ref, other]) if other is not None else None

    def prepare(key, source, flat=False):
        return _reuse(
            _models, (key, flat), lambda: SolarModel(source, site, flat=flat), pending
        )

    current = prepare(current_key, entities)
    reference = prepare(reference_key, other) if other is not None else None
    projections = {}
    xy = list(points.values())
    # Exact ordered samples include the calibrated bearing and sampling rule.
    # Do not reuse a point-in-time light result when only the minute changes.
    day_key = None
    if samples and xy:
        light = {k: v for k, v in request["light"].items() if k != "minute"}
        day_key = digest([light, request["locations"], xy, samples])

    def report(model, mode, revision, source, compare):
        timeline = []
        coords, probes, day = trees, xy, day_key
        if mode == "reference" and reference_layers is not None:
            coords, old = locations(reference_layers, request["locations"])
            probes = list(old.values())
            day = digest([day_key, probes])
        if day_key is not None:
            key = reference_key if mode == "reference" else current_key
            timeline = _reuse(
                _days,
                (key, mode, day),
                lambda: model.timeline(probes, samples),
                pending,
            )
        return {
            "mode": mode,
            "revision_id": revision,
            "zones": _zones(model, source),
            **({"sample_xy": probes} if probes != xy else {}),
            "rays": model.trace(probes, az, el),
            "areas": model.areas(az, el, compare, projections=projections),
            "tree_states": model.timeline(list(coords.values()), [(az, el)])[0],
            "timeline": [list(r) for r in zip(*timeline, strict=True)],
        }

    results = [
        report(current, "zones", rev, entities, reference),
        report(
            prepare(current_key, entities, flat=True), "maximum", rev, entities, None
        ),
    ]
    if reference is not None:
        results.append(
            report(
                reference, "reference", request["reference_revision_id"], other, current
            )
        )
    assumptions = [
        "상대 지면 0 m · 수목 밑동 · 판본별 지붕 높이 가정",
        "필로티 보류층 포함 불투명 · 외장재, 수관, 시설, 지형 및 주변 건물 제외",
        "면적은 CAD 근사 경계 기준 · 바닥 제외 · 접촉 포함",
    ]
    if any(a["repaired"] for a in layers["areas"] if a["kind"] == "site"):
        assumptions.append("단지 경계에 도면 형상 보정 후보가 포함됨")
    if samples:
        assumptions.append("위치·진북 가정 · 해발 0 m · 무굴절 · ΔT 67 s · 매분 30초")
    return {
        "scene_revision_id": rev,
        "calibration_id": request["calibration_id"],
        "input_hash": fingerprint,
        "algorithm": VERSION,
        "assumptions": assumptions,
        "azimuth_deg": az,
        "elevation_deg": el,
        "cad_azimuth_deg": (az - rotation(matrix)) % 360,
        "true_azimuth_deg": true_az,
        "locations": [{"key": k, "xy": v} for k, v in points.items()],
        "trees": list(trees),
        "models": results,
    }


def review(project, revision, actor, request):
    checked("SunRequest", request)
    if revision != request["scene_revision_id"]:
        raise Problem(
            409, "SOLAR_REVISION", "검토 판본이 달라졌습니다. 다시 선택하세요."
        )
    try:
        with connect() as db:
            inputs = _inputs(db, project, actor, request)
        data, reference, positions, prior = inputs
        files, matrix, entities = data.files, data.matrix, data.entities
        other = reference.entities if reference else None
        proof = data.inspect()
        # Both use the exact same ordered files and matrix. Match the
        # reference's own building imports against the shared sheet facts.
        if (
            reference
            and (saved := reference.scope.basis.get("signature"))
            and reference.signature(proof.checks) != saved
        ):
            raise Problem(
                409,
                "SITE_BASIS_CHANGED",
                "이전 판본의 판독 기준이 다릅니다. 검토 판본을 확인하세요.",
            )
        key = digest(
            [
                VERSION,
                proof.sha,
                reference.scope.identity() if reference else None,
                project,
                request,
                [f[:2] for f in files],
                matrix,
                entities,
                other,
                positions,
                prior,
            ]
        )
        with _lock:
            if key in _cache:
                _cache.move_to_end(key)
                cached = _cache[key]
            else:
                cached = None
        if cached is not None:
            # Byte and sheet checks may outlive an access or policy change.
            with connect() as db:
                if inputs != _inputs(db, project, actor, request):
                    raise ValueError("SOLAR_FRAME")
            return cached
        with site_review.slots:
            layers = site_review._layers(project, files, matrix)
            pending = []
            result = calculate(
                request,
                site_review.positioned(layers, positions),
                matrix,
                entities,
                other,
                key,
                (project, files),
                pending,
                site_review.positioned(layers, prior)
                if other and positions != prior
                else None,
            )
            if reference and not reference.scope.basis:
                result["assumptions"].append(
                    "비교 장면은 건물 형상만 사용합니다. 당시 조경 연결은 미확인으로, 현재 도면의 원문 위치에서 비교합니다."
                )
        # Re-authorize both revisions and the calibration after CPU work.
        with connect() as db:
            if inputs != _inputs(db, project, actor, request):
                raise ValueError("SOLAR_FRAME")
        _publish([*pending, (_cache, key, result)])
        return result
    except (GEOSException, ValueError, ArithmeticError) as exc:
        code = str(exc)
        reason = {
            "SOLAR_FRAME": "원본·보정 또는 판본의 좌표축이 다릅니다.",
            "SOLAR_NORTH": "방위표와 입력한 각도가 다르거나 복수입니다.",
            "SOLAR_LOCATION": "해당 도면의 원문 위치 또는 검토점 좌표를 확인하세요.",
            "MISSING_SITE": "건물과 연결된 단지 경계가 필요합니다.",
            "SOLAR_LIMIT": "분석할 건물 정점 또는 식재가 너무 많습니다.",
        }.get(
            code,
            "날짜·시각·시간대와 위치를 확인하세요."
            if code.startswith("SOLAR_")
            else "건물 높이·외곽·구역 분할과 상대 지면 0 m를 확인하세요.",
        )
        raise Problem(
            422,
            "SOLAR_HELD",
            reason
            + (" (" + code + ")" if code.isidentifier() and code.isupper() else ""),
        ) from exc
