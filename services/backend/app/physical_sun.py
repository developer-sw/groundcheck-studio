"""Planar canopy coverage and geometric shadows on an explicit horizontal plane."""

from calendar import isleap
from datetime import datetime
from math import asin, atan2, cos, degrees, pi, radians, sin, tan
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from .building_height import resolve_building
from .physical_common import feature, geojson, parts
from .solar_geometry import building_zones


def sun_position(stamp, timezone, latitude, longitude):
    """NOAA General Solar Position Calculations, east-positive longitude.

    https://gml.noaa.gov/grad/solcalc/solareqns.PDF
    No atmospheric refraction correction; azimuth clockwise from true north.
    """
    local = datetime.fromisoformat(stamp.upper()).astimezone(ZoneInfo(timezone))
    hour = local.hour + local.minute / 60 + local.second / 3600
    gamma = (
        2
        * pi
        / (365 + isleap(local.year))
        * (local.timetuple().tm_yday - 1 + (hour - 12) / 24)
    )
    correction = 229.18 * (
        0.000075
        + 0.001868 * cos(gamma)
        - 0.032077 * sin(gamma)
        - 0.014615 * cos(2 * gamma)
        - 0.040849 * sin(2 * gamma)
    )
    decl = (
        0.006918
        - 0.399912 * cos(gamma)
        + 0.070257 * sin(gamma)
        - 0.006758 * cos(2 * gamma)
        + 0.000907 * sin(2 * gamma)
        - 0.002697 * cos(3 * gamma)
        + 0.00148 * sin(3 * gamma)
    )
    minutes = (
        hour * 60 + correction + 4 * longitude - local.utcoffset().total_seconds() / 60
    )
    ha, lat = radians((minutes % 1440) / 4 - 180), radians(latitude)
    up = sin(lat) * sin(decl) + cos(lat) * cos(decl) * cos(ha)
    east = -cos(decl) * sin(ha)
    north = cos(lat) * sin(decl) - sin(lat) * cos(decl) * cos(ha)
    return degrees(asin(min(1, max(-1, up)))), degrees(atan2(east, north)) % 360


def length_input(entity, key):
    for p in entity["properties"]:
        if (
            p["key"] == key
            and p["state"] in ("known", "assumed")
            and p["unit"] == "m"
            and p["value"] is not None
            and (p["value"] > 0 or key == "height_m" and p["value"] == 0)
        ):
            return p["value"], p["state"], p["evidence_ids"]
    return None, "unknown", []


def footprint(db, entity, radius=None):
    geometry = geojson(entity["geometry"])
    if radius is None:
        return geometry
    return db.execute(
        """SELECT ST_AsGeoJSON(ST_Buffer(ST_GeomFromGeoJSON(%s),%s,32),12)::jsonb AS g""",
        (Jsonb(geometry), radius),
    ).fetchone()["g"]


def shadow_polygon(db, g, dx, dy):
    # Union the base, translated top, and projected vertical faces. This also
    # preserves concavities and handles the walls around polygon holes.
    if g["type"] == "Point":
        x, y = g["coordinates"]
        return (
            {"type": "LineString", "coordinates": [[x, y], [x + dx, y + dy]]}
            if dx or dy
            else g
        )
    return db.execute(
        """WITH base AS (SELECT ST_GeomFromGeoJSON(%s) AS g,%s::float8 dx,%s::float8 dy),
        faces AS (SELECT g FROM base UNION ALL SELECT ST_Translate(g,dx,dy) FROM base
                  UNION ALL SELECT ST_MakePolygon(ST_MakeLine(ARRAY[a,b,ST_Translate(b,dx,dy),ST_Translate(a,dx,dy),a]))
                  FROM base CROSS JOIN LATERAL ST_DumpSegments(g) s
                  CROSS JOIN LATERAL (SELECT ST_StartPoint(s.geom) a,ST_EndPoint(s.geom) b) edge
                  WHERE abs((ST_X(b)-ST_X(a))*dy-(ST_Y(b)-ST_Y(a))*dx)>1e-12)
        SELECT ST_AsGeoJSON(ST_UnaryUnion(ST_Collect(g)),12)::jsonb g FROM faces""",
        (Jsonb(g), dx, dy),
    ).fetchone()["g"]


def clipped_area(db, shapes, receiver, *, include_lit=False):
    row = db.execute(
        """WITH site AS (SELECT ST_GeomFromGeoJSON(%s) AS g),
        objects AS (SELECT ST_UnaryUnion(ST_Collect(ST_GeomFromGeoJSON(j))) AS g
                    FROM jsonb_array_elements(%s) j),
        cover AS (SELECT site.g AS site, ST_CollectionExtract(
             ST_Intersection(site.g,COALESCE(objects.g,ST_SetSRID('POLYGON EMPTY'::geometry,ST_SRID(site.g)))),3
             ) AS g FROM site,objects)
        SELECT ST_Area(g) AS area,ST_Area(site) AS total,ST_AsGeoJSON(g,12)::jsonb geo,
               CASE WHEN %s THEN ST_AsGeoJSON(ST_Difference(site,g),12)::jsonb END lit FROM cover""",
        (Jsonb(geojson(receiver["geometry"])), Jsonb(shapes), include_lit),
    ).fetchone()
    return row["area"], row["total"], parts(row["geo"]), parts(row["lit"])


def solar(db, project, docs):
    cfg = docs["analysis_profile"].get("solar", {})
    objects = {e["entity_id"]: e for e in docs["scene"]["entities"]}
    trees = [e for e in objects.values() if e["kind"] == "tree"]
    receiver = objects.get(cfg.get("receiver_entity_id"))
    site = receiver if receiver and receiver["geometry"]["type"] == "polygon" else None
    if site is None and not cfg.get("receiver_entity_id"):
        # A unique site boundary is a defined denominator for planar canopy coverage.
        sites = [e for e in objects.values() if e["kind"] == "site_boundary"]
        site = sites[0] if len(sites) == 1 else None
    sources = set(cfg.get("evidence_ids", []))
    coverage_sources = sources | set(site["evidence_ids"] if site else [])
    shapes = []
    missing = []
    assumed = False
    for e in trees:
        radius, state, refs = length_input(e, "canopy_radius_m")
        coverage_sources.update([*e["evidence_ids"], *refs])
        if radius is None:
            missing.append(e["label"] + "의 수관 반경")
        else:
            assumed |= state == "assumed"
            shapes.append(footprint(db, e, radius))
    if not site:
        missing.append("피복률의 분모가 되는 대상 구역 폴리곤")
    ids = [e["entity_id"] for e in trees] + ([site["entity_id"]] if site else [])
    area, total, plotted, _ = (
        clipped_area(db, shapes, site) if site else (None, None, [], [])
    )
    notes = ["원형 설계 수관의 평면 합집합. 수관이 겹치는 면적은 한 번 포함한다."]
    if assumed:
        notes.append("가정 상태의 수관 반경을 포함한다.")
    common = {
        "entity_ids": ids,
        "geometry": plotted[0] if plotted else None,
        "overlays": plotted[1:],
        "missing": missing,
        "evidence_ids": coverage_sources,
        "assumptions": notes,
        "state": ("unknown" if missing else "assumed" if assumed else "computed"),
    }
    result = [
        feature(
            "canopy_area_m2",
            "수관 평면 피복",
            None if missing else area,
            "m2",
            "구역 ∩ 수관 원형들의 합집합 면적",
            **common,
        ),
        feature(
            "canopy_cover_pct",
            "수관 피복률",
            None if missing or not total else 100 * area / total,
            "%",
            f"구역 안의 수관 피복 면적 ÷ 대상 구역 면적({total:g} m²) × 100"
            if total
            else "수관 피복 면적 ÷ 대상 구역 면적 × 100",
            **common,
        ),
    ]
    north = cfg.get("north_rotation_deg", docs["frame"].get("north_rotation_deg"))
    solar_samples = []
    altitude, azimuth = cfg.get("fixed_altitude_deg"), cfg.get("fixed_azimuth_deg")
    if altitude is not None and azimuth is not None:
        solar_samples.append((None, altitude, azimuth))
    lat, lon = cfg.get("latitude_deg"), cfg.get("longitude_deg")
    times = cfg.get("times", [])
    if lat is not None and lon is not None:
        solar_samples.extend(
            (t, *sun_position(t, docs["analysis_profile"]["timezone"], lat, lon))
            for t in times
        )
    unavailable = []
    if not receiver or receiver is not site or not cfg.get("horizontal_receiver"):
        unavailable.append("범위와 수평 투영 가정이 확인된 수광면")
    if north is None:
        unavailable.append("장면의 북쪽 회전각")
    if not solar_samples or (times and (lat is None or lon is None)):
        lacking = [
            label
            for v, label in (
                (lat, "위도"),
                (lon, "경도"),
                (times or None, "날짜·시각 및 시간대"),
            )
            if v is None
        ]
        result.append(
            feature(
                "solar_position",
                "태양 위치 입력",
                None,
                "deg",
                "날짜·위치 또는 명시한 태양 고도·방위각",
                entity_ids=ids,
                geometry=site["geometry"] if site else None,
                evidence_ids=sources,
                missing=[*unavailable, *lacking] or ["태양 고도와 방위각"],
            )
        )
    if unavailable and solar_samples:
        result.append(
            feature(
                "shadow_length_m",
                "시간별 그림자",
                None,
                "m",
                "수평면 그림자 길이 = 수직 높이 ÷ tan(태양 고도)",
                entity_ids=ids,
                geometry=site["geometry"] if site else None,
                missing=unavailable,
                evidence_ids=sources,
            )
        )
    if unavailable:
        return result
    casters = (
        [objects[c] for c in cfg["caster_ids"] if c in objects]
        if "caster_ids" in cfg
        else [
            e for e in objects.values() if e["kind"] in {"tree", "facility", "building"}
        ]
    )
    # Validate once per run, independently of the number of solar samples.
    # This path keeps the E08 receiver and its existing caster selection.
    reviewed = {}
    for e in casters:
        if e["kind"] == "building" and e.get("height_zones") is not None:
            try:
                reviewed[e["entity_id"]] = building_zones(e)
            except ValueError:
                pass  # Report a held caster below; never use a fallback height.
    receiver_refs = set(receiver["evidence_ids"]) | sources
    for at, alt, az in solar_samples:
        method = (
            "NOAA 계절각·균시차 근사, 진북 기준" if at else "직접 지정한 고도·방위각"
        )
        base_notes = [
            method,
            "수평 수광면과 같은 기준고에서 수직으로 선 물체. 지형 차폐·굴절·투과율 제외.",
        ]
        for key, label, value in (
            ("solar_altitude_deg", "태양 고도", alt),
            ("solar_azimuth_deg", "태양 방위각", az),
        ):
            result.append(
                feature(
                    key,
                    label,
                    value,
                    "deg",
                    method,
                    at=at,
                    entity_ids=[receiver["entity_id"]],
                    geometry=receiver["geometry"],
                    evidence_ids=receiver_refs,
                    assumptions=base_notes,
                )
            )
        if alt <= 0:
            result.append(
                feature(
                    "shadow_length_m",
                    "태양이 지평선 아래",
                    None,
                    "m",
                    "태양 고도가 0° 이하",
                    outcome="not_applicable",
                    geometry=receiver["geometry"],
                    entity_ids=[receiver["entity_id"]],
                    at=at,
                    evidence_ids=receiver_refs,
                    assumptions=base_notes,
                )
            )
            continue
        all_shadows = []
        assumed_height_or_radius = False
        unmodelled = [
            f"현재 장면에 없는 차폐 객체 {eid}"
            for eid in cfg.get("caster_ids", [])
            if eid not in objects
        ]
        area_refs = set(receiver_refs)
        for e in casters:
            eid = e["entity_id"]
            if eid in reviewed:
                assumed_height_or_radius = True
                bearing = radians(az + north)
                for zone, raw in zip(
                    reviewed[eid], e["height_zones"]["zones"], strict=True
                ):
                    length = (
                        0.0 if alt >= 90 - 1e-10 else zone.roof_m / tan(radians(alt))
                    )
                    g = shadow_polygon(
                        db,
                        {"type": "Polygon", "coordinates": zone.rings},
                        -length * sin(bearing),
                        -length * cos(bearing),
                    )
                    all_shadows.append(g)
                    geometries = parts(g)
                    basis = (
                        receiver_refs
                        | set(e["evidence_ids"])
                        | set(raw["evidence_ids"])
                    )
                    area_refs.update(basis)
                    result.append(
                        feature(
                            "shadow_length_m",
                            f"{e['label']} · {zone.zone_id} 그림자 길이",
                            length,
                            "m",
                            "L = 구역 높이 / tan(태양 고도)",
                            state="assumed",
                            at=at,
                            geometry=geometries[0] if geometries else None,
                            overlays=geometries[1:],
                            entity_ids=[eid, receiver["entity_id"]],
                            evidence_ids=basis,
                            assumptions=[
                                *base_notes,
                                f"고도 {alt:.3f}°, 방위각 {az:.3f}°, 북쪽 회전 {north:g}°",
                                f"검수 구역 {raw['floors']}층 × 가정 층고 {raw['floor_height_m']:g} m",
                            ],
                            identity=zone.zone_id,
                        )
                    )
                continue
            building = resolve_building(e) if e["kind"] == "building" else None
            if building:
                height, state = building["height_m"], building["height_state"]
                refs = building["evidence_ids"]
            else:
                height, state, refs = length_input(e, "height_m")
                v = e["vertical"]
                if (
                    height is None
                    and v["status"] in ("known", "assumed")
                    and v["z_min_m"] is not None
                    and v["z_max_m"] is not None
                ):
                    height, state = v["z_max_m"] - v["z_min_m"], v["status"]
            radius, rs, rr = (
                length_input(e, "canopy_radius_m")
                if e["kind"] == "tree"
                else (None, "known", [])
            )
            needs = []
            if e.get("height_zones") is not None:
                needs.append(
                    "다중 높이 건물의 구역별 경계·층고·저장 형상과 상대 지면 0 m 확인"
                )
            elif building and building["conflict"]:
                needs.append("건물 높이 또는 하단 표고의 상충 근거 검토")
            elif height is None:
                needs.append("물체 높이 또는 확인된 상·하단 표고")
            if e["kind"] == "tree" and radius is None:
                needs.append("수관 반경")
            basis = receiver_refs | set(e["evidence_ids"] + refs + rr)
            area_refs.update(basis)
            notes = [
                *base_notes,
                f"고도 {alt:.3f}°, 방위각 {az:.3f}°, 북쪽 회전 {north:g}°",
            ]
            if building and building["source"] == "floors":
                notes.append(f"층수 × 가정 층고로 계산한 높이 {height:g} m를 사용했다.")
            if radius:
                notes.append("수관을 불투명 수직 원기둥으로 근사했다.")
            length = None
            geometries = []
            if not needs:
                assumed_height_or_radius |= state == "assumed" or rs == "assumed"
                length = 0.0 if alt >= 90 - 1e-10 else height / tan(radians(alt))
                bearing = radians(az + north)
                g = shadow_polygon(
                    db,
                    footprint(db, e, radius),
                    -length * sin(bearing),
                    -length * cos(bearing),
                )
                all_shadows.append(g)
                geometries = parts(g)
            else:
                unmodelled.extend(e["label"] + " · " + message for message in needs)
            result.append(
                feature(
                    "shadow_length_m",
                    e["label"] + " 그림자 길이",
                    length,
                    "m",
                    "L = H / tan(태양 고도)",
                    state="unknown"
                    if needs
                    else "assumed"
                    if state == "assumed" or rs == "assumed"
                    else "computed",
                    at=at,
                    geometry=geometries[0] if geometries else e["geometry"],
                    overlays=geometries[1:],
                    entity_ids=[eid, receiver["entity_id"]],
                    evidence_ids=basis,
                    missing=needs,
                    assumptions=notes,
                )
            )
        shaded, total, shade, lit = clipped_area(
            db, all_shadows, receiver, include_lit=not unmodelled
        )
        for key, label, val, unit, formula, geometries in (
            (
                "shadow_area_m2",
                "수광면에 드리운 그림자",
                shaded,
                "m2",
                "수광면 ∩ 전체 투영 그림자 합집합",
                shade,
            ),
            (
                "sunlit_fraction",
                "직사광을 받는 면적 비율",
                1 - shaded / total if total else None,
                "ratio",
                "(수광면 면적 − 그림자 면적) / 수광면 면적",
                lit,
            ),
        ):
            result.append(
                feature(
                    key,
                    label,
                    None if unmodelled else val,
                    unit,
                    formula,
                    at=at,
                    missing=unmodelled,
                    state="unknown"
                    if unmodelled or val is None
                    else "assumed"
                    if assumed_height_or_radius
                    else "computed",
                    geometry=geometries[0] if geometries else None,
                    overlays=geometries[1:],
                    entity_ids=[
                        receiver["entity_id"],
                        *[e["entity_id"] for e in casters],
                    ],
                    evidence_ids=area_refs,
                    assumptions=base_notes,
                )
            )
    return result
