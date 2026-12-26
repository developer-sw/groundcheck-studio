"""Turn a reviewed CAD hypothesis into a versioned, editable building.

The only writable parameters are perpendicular offsets and storey heights.
Neither a client mesh nor a client polygon is a source of geometric truth.
"""

from itertools import groupby
from math import dist

from shapely import LineString, Point, Polygon
from shapely.errors import GEOSException

from .height_zones import build_mesh, partition, reject
from .store import Problem, checked, digest, finite


def _distance(value):
    if type(value) not in (float, int) or not finite(value):
        reject("경계와 층고는 유한한 미터 값이어야 합니다.")
    return float(value) if value else 0.0


def _boundary(footprint, cut, offset, direction=None):
    a, b = cut["points"]
    length = dist(a, b)
    if length <= 1e-8:
        reject("공통선의 방향을 판독할 수 없습니다.")
    dx, dy = [(end - start) / length for start, end in zip(a, b, strict=True)]
    # Pre-GC04 models use the right-hand normal. Preserve their signed edits.
    if direction and direction[0] * dy - direction[1] * dx < 0:
        shift = -offset
    else:
        shift = offset
    reach = footprint.length
    if abs(offset) >= reach:
        reject("수정한 선이 건물 밖에 있습니다.")
    through = LineString(
        [
            (a[0] + shift * dy + t * dx, a[1] - shift * dx + t * dy)
            for t in (-reach, reach)
        ]
    )
    clipped = footprint.intersection(through)
    if (
        not isinstance(clipped, LineString)
        or clipped.is_empty
        or len(clipped.coords) != 2
        or clipped.length <= 1e-8
    ):
        reject("수정한 선이 외곽을 벗어나거나 여러 구간을 가릅니다.")
    return {
        "boundary_id": cut["boundary_id"],
        "points": [list(p) for p in clipped.coords],
        "offset_m": offset,
    }


def _model(proposal, base, default, offsets, heights=None):
    rings = proposal["rings"]
    if set(offsets) != {c["boundary_id"] for c in proposal["cuts"]}:
        reject("현재 원본의 모든 경계 위치를 다시 검토하세요.")
    shell = Polygon(rings[0], rings[1:])
    if not shell.is_valid:
        reject("원본 외곽의 자기교차 또는 내부 구멍을 확인하세요.")
    boundaries = [
        _boundary(
            shell,
            c,
            _distance(offsets[c["boundary_id"]]),
            proposal.get("offset_direction"),
        )
        for c in proposal["cuts"]
    ]
    pieces = partition(rings, [b["points"] for b in boundaries])
    remaining = [(r, Polygon(r[0], r[1:])) for r in pieces]
    zones = []
    # Source labels arrive ordered along the shared normal. A boundary may
    # move, but it may never silently transfer a label to a different zone.
    labels = proposal["labels"]
    if len({v["handle"] for v in labels}) != len(labels):
        reject("중복된 층수 원문입니다.")
    for floors, group in groupby(labels, key=lambda v: v["floors"]):
        members = list(group)
        match = next(
            (
                pair
                for pair in remaining
                if all(
                    pair[1].contains(Point(v["point"]))
                    and (
                        not v.get("baseline")
                        or pair[1].contains_properly(LineString(v["baseline"]))
                    )
                    for v in members
                )
            ),
            None,
        )
        if match is None:
            reject("경계가 층수 문자를 지나거나 다른 구역의 원문을 포함합니다.")
        remaining.remove(match)
        uid = (
            "zone-"
            + digest(
                [
                    proposal["source_version_id"],
                    proposal["handle"],
                    sorted(v["handle"] for v in members),
                ]
            )[:24]
        )
        height = default if heights is None else _distance(heights.get(uid))
        if not 0 < height <= 100:
            reject("가정 층고는 0m 초과 100m 이하여야 합니다.")
        zones.append(
            {
                "zone_id": uid,
                "rings": match[0],
                "area_m2": match[1].area,
                "floor_height_m": height,
                "floors": floors,
                "evidence_ids": [v["evidence_id"] for v in members],
            }
        )
    if remaining or (
        heights is not None and set(heights) != {z["zone_id"] for z in zones}
    ):
        reject("층수 원문과 구역의 대응을 다시 확인하세요.")
    for i, b in enumerate(boundaries):
        b["zone_ids"] = [z["zone_id"] for z in zones[i : i + 2]]
        mid = LineString(b["points"]).interpolate(0.5, normalized=True)
        if any(
            Polygon(z["rings"][0], z["rings"][1:]).boundary.distance(mid) > 1e-8
            for z in zones[i : i + 2]
        ):
            reject("원문 순서와 인접한 단차 구역이 다릅니다.")
    data = {
        "state": "assumed",
        "base_m": base,
        "floor_height_m": default,
        "zones": zones,
        "boundaries": boundaries,
        "proposal": proposal,
        "review_hash": digest(
            [
                proposal["basis_hash"],
                base,
                [(b["boundary_id"], b["offset_m"]) for b in boundaries],
                [(z["zone_id"], z["floor_height_m"]) for z in zones],
            ]
        ),
    }
    if proposal.get("projections"):
        from .cad_zone_evidence import projection_parts

        data.update(
            confirm_projection=True,
            projection_parts=projection_parts(proposal["projections"], zones),
        )
    data["mesh"] = build_mesh({"geometry": {"rings": rings}, "height_zones": data})
    return checked("HeightZoneModel", data)


def _checked_model(*args):
    try:
        return _model(*args)
    except (GEOSException, OverflowError) as exc:
        raise Problem(
            422, "INVALID_HEIGHT_ZONES", "경계 위치와 외곽 교차점을 확인하세요."
        ) from exc


def adopt(proposal, decision):
    if (
        not decision
        or decision["state"] != "assumed"
        or decision["handle"] != proposal["handle"]
        or decision["basis_hash"] != proposal["basis_hash"]
    ):
        return None
    if proposal.get("projections") and decision.get("confirm_projection") is not True:
        reject(
            "블록 선형 범위를 벗어난 부분의 높이는 미확인입니다. 보류하거나 전체 외곽 가정을 별도 승인하세요."
        )
    return _checked_model(
        proposal,
        _distance(decision["base_m"]),
        _distance(decision["floor_height_m"]),
        decision["offsets_m"],
    )


def revise(current, command):
    if not current or current["review_hash"] != command["review_hash"]:
        raise Problem(
            409, "CONTEXT_CONFLICT", "구역 판본이 바뀌었습니다. 최신 경계를 확인하세요."
        )
    return _checked_model(
        current["proposal"],
        current["base_m"],
        current["floor_height_m"],
        command["offsets_m"],
        command["floor_heights_m"],
    )
