"""Planar pedestrian sections and point-to-point routing on the registered walkable polygons."""

from heapq import heappop, heappush
from itertools import combinations, pairwise
from math import dist, hypot, isclose

from psycopg.types.json import Jsonb

from .physical_common import feature, geojson, parts
from .proposal_intent import accepted_for, tied_conditions, unresolved_condition
from .spatial_rules import GEOMETRIES, geometry_record, metric, prop, setting

WIDTH = "각 중심선 구간의 수직 단면에서 보행면 − 등록 장애물의 가장 넓은 연속 통행띠를 구한 뒤, 구간 안 최솟값을 사용."
CONNECTED = "두 연결점이 같은 잔여 평면 보행면 성분에 포함되면 1, 아니면 0."
LENGTH = "장애물을 뺀 보행 다각형 내부의 가시선 그래프에서 두 연결점 사이의 최단 경로 길이."
DETOUR = "장애물을 고려한 최단거리 − 동일 보행면에서 장애물을 제외한 최단거리."
NOTE = "등록된 로컬 평면, 통행면과 장애물 기준. 점 경로의 연결성·우회거리와 실제 유효 폭을 별도 계산합니다. 경사·단차·통행 허가 여부는 별도 검토 대상입니다."
KEYS = (
    ("effective_width_m", "구간 유효 폭", "m", WIDTH),
    ("walk_connected", "보행면 연결성", "count", CONNECTED),
    ("walk_route_length_m", "등록 통행면 최단 경로", "m", LENGTH),
    ("walk_detour_m", "장애물로 인한 우회거리", "m", DETOUR),
)


def walkable_area(db, surfaces, obstacles):
    sql = (
        GEOMETRIES
        + """
        , surface AS (SELECT ST_UnaryUnion(ST_Collect(g ORDER BY id)) AS g FROM shapes WHERE id=ANY(%s)),
        obstacles AS (SELECT ST_UnaryUnion(ST_Collect(g ORDER BY id)) AS g FROM shapes WHERE id=ANY(%s))
        SELECT ST_AsGeoJSON(s.g,17,0)::jsonb AS base,
               ST_AsGeoJSON(CASE WHEN o.g IS NULL THEN s.g ELSE ST_Difference(s.g,o.g) END,17,0)::jsonb AS free
        FROM surface s,obstacles o
    """
    )
    geometries = Jsonb([geometry_record(e) for e in [*surfaces, *obstacles]])
    return db.execute(
        sql, (geometries, [s["entity_id"] for s in surfaces], [o["entity_id"] for o in obstacles])
    ).fetchone()


def component(db, area, a, b):
    return db.execute(
        """
        WITH c AS (SELECT (ST_Dump(ST_CollectionExtract(ST_SetSRID(ST_GeomFromGeoJSON(%s),0),3))).geom AS g),
        anchors AS (SELECT ST_Point(%s,%s) AS a,ST_Point(%s,%s) AS b)
        SELECT ST_AsGeoJSON(g,17,0)::jsonb AS poly, ST_Covers(g,ST_MakeLine(a,b)) AS direct
        FROM c,anchors WHERE ST_Covers(g,a) AND ST_Covers(g,b) LIMIT 1
    """,
        (Jsonb(area), *a, *b),
    ).fetchone()


def shortest(db, component, a, b):
    if component["direct"]:
        return dist(a, b), [a, b], []
    # Shortest paths in a plane with polygon obstacles turn only at polygon vertices.
    vertices = list(
        dict.fromkeys(
            [
                tuple(a),
                tuple(b),
                *(tuple(pt) for ring in component["poly"]["coordinates"] for pt in ring[:-1]),
            ]
        )
    )
    if len(vertices) > 768:
        return (
            None,
            [],
            ["가시선 최단거리 계산 범위의 꼭짓점이 많습니다. 보행면을 구간별로 나눠 주세요."],
        )
    edges = db.execute(
        """
        WITH area AS (SELECT ST_SetSRID(ST_GeomFromGeoJSON(%s),0) AS g),
        pts AS (SELECT n::int-1 AS id,ST_Point((xy->>0)::float8,(xy->>1)::float8) AS g
                FROM jsonb_array_elements(%s) WITH ORDINALITY AS v(xy,n))
        SELECT a.id AS a,b.id AS b,ST_Distance(a.g,b.g) AS length FROM pts a
        JOIN pts b ON a.id<b.id CROSS JOIN area WHERE ST_Covers(area.g,ST_MakeLine(a.g,b.g)) ORDER BY a.id,b.id
    """,
        (Jsonb(component["poly"]), Jsonb(vertices)),
    )
    graph = [[] for _ in vertices]
    for edge in edges:
        graph[edge["a"]].append((edge["b"], edge["length"]))
        graph[edge["b"]].append((edge["a"], edge["length"]))
    best = {0: 0.0}
    parent = {}
    queue = [(0.0, 0)]
    while queue:
        length, node = heappop(queue)
        if node == 1:
            chain = [node]
            while chain[-1] != 0:
                chain.append(parent[chain[-1]])
            return length, [list(vertices[n]) for n in reversed(chain)], []
        if length > best[node]:
            continue
        for other, weight in graph[node]:
            new = length + weight
            if new < best.get(other, float("inf")):
                best[other] = new
                parent[other] = node
                heappush(queue, (new, other))
    return None, [], ["등록 보행면의 경계에서 통과 가능한 가시선 경로 확인"]


def thresholds(docs, path, route):
    values = []
    refs = set(route["evidence_ids"])
    missing = []
    if route["minimum_width_m"] is not None:
        values.append((route["minimum_width_m"], False))
    scoped, ambiguous = accepted_for(
        {
            "entities": docs["scene"]["entities"],
            "requirements": docs["requirement_set"]["requirements"],
        },
        path,
    )
    for req in scoped:
        if req["strength"] != "hard":
            continue
        for value in req["values"]:
            condition = {**req, "values": [value]}
            if unresolved_condition(condition, "width_m"):
                missing.append("승인된 폭 조건의 확인된 수치와 단위")
                refs.update([*req["evidence_ids"], *value["evidence_ids"]])
                continue
            for bound in tied_conditions(condition, "width_m"):
                if bound.operator in {"gt", "gte"}:
                    values.append((float(bound.value), bound.operator == "gt"))
                    refs.update([*req["evidence_ids"], *value["evidence_ids"]])
    for req in ambiguous:
        if req["strength"] == "hard" and (
            tied_conditions(req, "width_m") or unresolved_condition(req, "width_m")
        ):
            missing.append("승인된 보행 폭 요구의 적용 경로")
            refs.update(req["evidence_ids"])
    for rule in docs["rule_pack"]["rules"]:
        if rule["evaluator_key"] != "path_width" or rule["enforcement"] != "hard":
            continue
        if rule.get("scope_entity_ids") and path["entity_id"] not in rule["scope_entity_ids"]:
            continue
        p = setting(rule, "min_width_m")
        refs.update(rule["evidence_ids"])
        refs.update(p.get("evidence_ids", []))
        val = metric(p, "m")
        if val is not None:
            values.append((val, p.get("operator") == "gt"))
        else:
            missing.append("확인된 필수 보행 폭 기준값")
    if not values:
        missing.append("적용할 최소 보행 폭 기준")
    limit, strict = max(values) if values else (None, False)
    return limit, strict, refs, missing


def ring_edges(area):
    return [
        (p, q)
        for part in parts(area)
        if part["type"] == "polygon"
        for ring in part["rings"]
        for p, q in pairwise(ring)
    ]


def subdivisions(start, end, edges):
    length = dist(start, end)
    if length == 0:
        return []
    dx, dy = (end[0] - start[0]) / length, (end[1] - start[1]) / length

    def uv(pt):
        x, y = pt[0] - start[0], pt[1] - start[1]
        return x * dx + y * dy, -x * dy + y * dx

    stations = {0.0, length}
    for p, q in edges:
        u, v = uv(p)
        w, z = uv(q)
        if 0 < u < length:
            stations.add(u)
        if v * z < 0:
            cross = u + (w - u) * (-v) / (z - v)
            if 0 < cross < length:
                stations.add(cross)
    positions = sorted(stations)
    return [(start, dx, dy, lo, hi) for lo, hi in pairwise(positions) if hi - lo > 1e-9]


def point_at(seg, at, offset=0):
    start, dx, dy, lo, hi = seg
    station = lo + (hi - lo) * at
    return [start[0] + station * dx - offset * dy, start[1] + station * dy + offset * dx]


def meets_width(value, limit, strict):
    if isclose(value, limit, rel_tol=1e-12, abs_tol=1e-9):
        return not strict
    return value > limit


CUT_SQL = """
  WITH area AS (SELECT ST_SetSRID(ST_GeomFromGeoJSON(%s),0) AS base,ST_SetSRID(ST_GeomFromGeoJSON(%s),0) AS free),
  cuts AS (SELECT i,ST_MakeLine(ST_Point(x0,y0),ST_Point(x1,y1)) AS line,ST_Point(cx,cy) AS centre
           FROM jsonb_to_recordset(%s) AS t(i integer,x0 float8,y0 float8,x1 float8,y1 float8,cx float8,cy float8)),
  obstacles AS (SELECT id,ST_SetSRID(ST_GeomFromGeoJSON(shape),0) AS g FROM jsonb_to_recordset(%s) AS t(id text,shape jsonb)),
  corridor AS (SELECT DISTINCT ON (i) i,line,d.geom AS original,free
      FROM cuts CROSS JOIN area CROSS JOIN LATERAL ST_Dump(ST_CollectionExtract(ST_Intersection(base,line),2)) d
      WHERE ST_DWithin(d.geom,centre,1e-9) ORDER BY i,ST_Length(d.geom) DESC),
  slots AS (SELECT i,line,original,free,(d).geom AS slot
      FROM corridor LEFT JOIN LATERAL ST_Dump(ST_CollectionExtract(ST_Intersection(free,original),2)) d ON true)
  SELECT i,CASE WHEN slot IS NULL OR ST_IsEmpty(slot) THEN NULL ELSE ST_AsGeoJSON(slot,17,0)::jsonb->'coordinates' END AS coords,
      ARRAY(SELECT id FROM obstacles WHERE ST_Intersects(g,original) ORDER BY id) AS obstacles
  FROM slots ORDER BY i,ST_LineLocatePoint(line,ST_LineInterpolatePoint(slot,0.5))
"""


def samples(db, area, segments, obstacles):
    pts = [p for start, *_ in segments for p in [start]]
    pts.extend(p for p, _ in ring_edges(area["base"]))
    xs, ys = zip(*pts)
    span = hypot(max(xs) - min(xs), max(ys) - min(ys)) * 2 + 1
    cuts = []
    for seg in segments:
        for at in (0.25, 0.75):
            a, b, c = point_at(seg, at, -span), point_at(seg, at, span), point_at(seg, at)
            cuts.append(
                {
                    "i": len(cuts),
                    "x0": a[0],
                    "y0": a[1],
                    "x1": b[0],
                    "y1": b[1],
                    "cx": c[0],
                    "cy": c[1],
                }
            )
    rows = db.execute(
        CUT_SQL,
        (
            Jsonb(area["base"]),
            Jsonb(area["free"]),
            Jsonb(cuts),
            Jsonb([geometry_record(e) for e in obstacles]),
        ),
    )
    widths = [[] for _ in cuts]
    refs = [set() for _ in cuts]
    for row in rows:
        i = row["i"]
        refs[i].update(row["obstacles"])
        if not row["coords"]:
            continue
        _, dx, dy, _, _ = segments[i // 2]
        cx, cy = cuts[i]["cx"], cuts[i]["cy"]
        offsets = [-(pt[0] - cx) * dy + (pt[1] - cy) * dx for pt in row["coords"]]
        widths[i].append((min(offsets), max(offsets)))
    return widths, refs


def bottleneck(seg, first, last):
    # No polygon vertex falls between successive stations. Each strip edge is affine
    # there. The minimum of max(strip widths) occurs at an end or at an intersection.
    if len(first) != len(last):
        return None, None
    if not first:
        return 0.0, {"type": "point", "coordinates": point_at(seg, 0.5)}

    def interval(pair, t):
        a, b = pair
        return tuple(x + (y - x) * 2 * (t - 0.25) for x, y in zip(a, b, strict=True))

    pairs = list(zip(first, last, strict=True))
    lines = []
    for pair in pairs:
        lo, hi = interval(pair, 0)
        lo1, hi1 = interval(pair, 1)
        lines.append((hi - lo, (hi1 - lo1) - (hi - lo)))
    locations = {0.0, 0.5, 1.0}
    for (a, m), (b, n) in combinations(lines, 2):
        if m != n and 0 < (t := (b - a) / (m - n)) < 1:
            locations.add(t)

    def at(t):
        return max((max(0, a + t * m), i) for i, (a, m) in enumerate(lines))

    width = min(at(t)[0] for t in locations)
    t = min(
        (t for t in locations if isclose(at(t)[0], width, rel_tol=1e-12, abs_tol=1e-10)),
        key=lambda t: abs(t - 0.5),
    )
    index = at(t)[1]
    offsets = interval(pairs[index], t)
    endpoints = [point_at(seg, t, o) for o in offsets]
    shape = (
        {"type": "polyline", "coordinates": endpoints}
        if width > 1e-9
        else {"type": "point", "coordinates": endpoints[0]}
    )
    return width, shape


def unknown_route(missing, ids=(), geometry=None, refs=(), keys=KEYS):
    return [
        feature(
            k,
            label,
            None,
            unit,
            formula,
            entity_ids=ids,
            geometry=geometry,
            evidence_ids=refs,
            missing=missing,
            assumptions=[NOTE],
        )
        for k, label, unit, formula in keys
    ]


def calculate_route(db, docs, route, entities, registration=None):
    route_id = route["path_entity_id"]
    path = entities.get(route_id)
    starts = [entities.get(route[n]) for n in ("start_entity_id", "end_entity_id")]
    surface_ids = route["surface_entity_ids"]
    obstacle_ids = route["obstacle_entity_ids"]
    ids = list(
        dict.fromkeys(
            [
                route_id,
                *surface_ids,
                *obstacle_ids,
                route["start_entity_id"],
                route["end_entity_id"],
            ]
        )
    )
    known = [eid for eid in ids if eid in entities]
    refs = set(route["evidence_ids"])
    missing = []
    if registration and registration.needs_controls(known):
        from .cad_registration import REGISTRATION_INPUT

        missing.append(REGISTRATION_INPUT)
    for eid in known:
        refs.update(entities[eid]["evidence_ids"])
    if not path or path["geometry"]["type"] != "polyline":
        missing.append("등록된 보행 경로 중심선")
    if not surface_ids or any(
        e not in entities or entities[e]["geometry"]["type"] != "polygon" for e in surface_ids
    ):
        missing.append("검토할 보행면의 평면 다각형")
    if any(e not in entities or entities[e]["geometry"]["type"] != "polygon" for e in obstacle_ids):
        missing.append("장애물의 확인된 평면 윤곽")
    if missing:
        return unknown_route(missing, known, path["geometry"] if path else None, refs)
    surfaces = [entities[e] for e in surface_ids]
    obstacles = [entities[e] for e in obstacle_ids]
    area = walkable_area(db, surfaces, obstacles)
    edges = ring_edges(area["base"]) + ring_edges(area["free"])
    # Even adjacent/overlapping obstacles with the same outer boundary retain
    # separate object references where their individual registered footprints change.
    edges += [edge for e in obstacles for edge in ring_edges(geojson(e["geometry"]))]
    coords = path["geometry"]["coordinates"]
    segments = [seg for p, q in pairwise(coords) for seg in subdivisions(p, q, edges)]
    results = []
    limit, strict, threshold_refs, threshold_missing = thresholds(docs, path, route)
    design_property = prop(path, "width_m")
    design_width = metric(design_property, "m")
    threshold_refs.update(design_property.get("evidence_ids", []))
    if design_width is None:
        design_note = "같은 구간의 등록 설계 폭은 미확인입니다."
    elif limit is None or threshold_missing:
        design_note = (
            f"같은 구간의 등록 설계 폭은 {design_width:g} m입니다. 적용 기준은 미확인입니다."
        )
    else:
        compliant = meets_width(design_width, limit, strict)
        design_note = f"같은 구간의 등록 설계 폭 {design_width:g} m · 기준 {'>' if strict else '≥'} {limit:g} m · {'충족' if compliant else '미달'}."
    if segments:
        widths, refs_at = samples(db, area, segments, obstacles)
        for i, seg in enumerate(segments):
            width, cut = bottleneck(seg, widths[i * 2], widths[i * 2 + 1])
            affected = sorted(refs_at[i * 2] | refs_at[i * 2 + 1])
            geometry = {"type": "polyline", "coordinates": [point_at(seg, 0), point_at(seg, 1)]}
            selected = [route_id, *surface_ids, *affected]
            basis = threshold_refs | set().union(
                *(set(entities[e]["evidence_ids"]) for e in selected)
            )
            reasons = [*threshold_missing]
            if width is None:
                reasons.append("복합 단면의 통행띠 대응을 확인할 상세 경계")
            outcome = "unknown"
            if width is not None and limit is not None and not reasons:
                passed = meets_width(width, limit, strict)
                outcome = "pass" if passed else "fail"
            assumptions = [
                design_note,
                NOTE,
                "같은 횡단면에서 분리된 두 통로의 폭은 합산하지 않습니다.",
            ]
            if width is not None and limit is not None and width < limit - 1e-9:
                assumptions.append(f"기준 {limit:g} m 대비 {limit - width:g} m 미달.")
            results.append(
                feature(
                    "effective_width_m",
                    f"{path['label']} 구간 {i + 1} 유효 폭",
                    width,
                    "m",
                    WIDTH,
                    entity_ids=selected,
                    geometry=geometry,
                    overlays=([cut] if cut else []) + [entities[e]["geometry"] for e in affected],
                    evidence_ids=basis,
                    assumptions=assumptions,
                    missing=reasons,
                    outcome=outcome,
                    threshold=limit,
                    identity=i,
                )
            )
    else:
        results.append(
            feature(
                "effective_width_m",
                "유효 폭",
                None,
                "m",
                WIDTH,
                entity_ids=known,
                geometry=path["geometry"],
                missing=["길이가 있는 보행 중심선"],
                evidence_ids=refs,
            )
        )
    if any(not p or p["geometry"]["type"] != "point" for p in starts):
        return results + unknown_route(
            ["등록된 시작 연결점과 도착 연결점"], known, path["geometry"], refs, KEYS[1:]
        )
    a, b = [p["geometry"]["coordinates"] for p in starts]
    if a == b:
        return results + unknown_route(
            ["서로 다른 위치의 시작·도착 연결점"], known, path["geometry"], refs, KEYS[1:]
        )
    free = component(db, area["free"], a, b)
    basic = component(db, area["base"], a, b)
    connected = free is not None
    geom = path["geometry"]
    base_args = {
        "entity_ids": ids,
        "evidence_ids": refs,
        "geometry": geom,
        "assumptions": [NOTE],
        "overlays": [p["geometry"] for p in starts] + [o["geometry"] for o in obstacles],
    }
    results.append(
        feature(
            "walk_connected",
            f"{path['label']} 연결성",
            int(connected),
            "count",
            CONNECTED,
            **base_args,
            outcome="pass" if connected else "fail",
            threshold=1,
        )
    )
    if connected:
        walked, points, reasons = shortest(db, free, a, b)
        direct, _, base_issues = (
            shortest(db, basic, a, b)
            if basic is not None
            else (None, [], ["원래 통행면에서 연결되는 두 점"])
        )
        if points:
            base_args["geometry"] = {"type": "polyline", "coordinates": points}
    else:
        walked = direct = None
        reasons = ["등록된 통행면에서 두 연결점 사이의 연속 통로 없음"]
        base_issues = []
    results.append(
        feature(
            "walk_route_length_m",
            f"{path['label']} 최단 경로 길이",
            walked,
            "m",
            LENGTH,
            **base_args,
            missing=reasons,
        )
    )
    detour = max(0.0, walked - direct) if walked is not None and direct is not None else None
    results.append(
        feature(
            "walk_detour_m",
            f"{path['label']} 우회거리",
            detour,
            "m",
            DETOUR,
            **base_args,
            missing=[*reasons, *base_issues],
        )
    )
    return results


def walk(db, project, docs):
    routes = docs["analysis_profile"].get("walk_routes", [])
    if not routes:
        return unknown_route(["검수한 통행면·장애물·경로·연결점 구성"])
    entities = {e["entity_id"]: e for e in docs["scene"]["entities"]}
    return [
        f for route in routes
        for f in calculate_route(db, docs, route, entities, docs.get("cad_registration"))
    ]
