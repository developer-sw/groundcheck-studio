"""Piecewise planar surface flow on a sourced triangulation, in local metres."""

import itertools
from collections import defaultdict
from dataclasses import dataclass
from math import atan2, degrees, dist, hypot

from psycopg.types.json import Jsonb

from .physical_common import feature, geojson

EPS = 1e-8


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def sub(a, b):
    return a[0] - b[0], a[1] - b[1]


@dataclass
class Face:
    ids: tuple
    xy: tuple
    levels: tuple
    grad: tuple
    refs: set

    @property
    def center(self):
        return tuple(sum(p[i] for p in self.xy) / 3 for i in (0, 1))

    @property
    def shape(self):
        return {"type": "polygon", "rings": [list(self.xy) + [self.xy[0]]]}

    def altitude(self, p):
        return self.levels[0] + sum(self.grad[i] * (p[i] - self.xy[0][i]) for i in (0, 1))

    def exit(self, point):
        dx, dy = self.grad
        norm = hypot(dx, dy)
        if norm < EPS:
            return None
        ray = (-dx / norm, -dy / norm)
        hits = []
        for i in range(3):
            a, b = self.xy[i], self.xy[(i + 1) % 3]
            edge = sub(b, a)
            denom = cross(ray, edge)
            if abs(denom) < EPS:
                continue
            offset = sub(a, point)
            t, u = cross(offset, edge) / denom, cross(offset, ray) / denom
            if t > EPS and -EPS <= u <= 1 + EPS:
                hits.append((t, i))
        if not hits:
            return None
        t, i = min(hits)
        return (point[0] + t * ray[0], point[1] + t * ray[1]), i


def face_from(spec, objects):
    try:
        points = [objects[k] for k in spec["sample_ids"]]
    except KeyError:
        return None, "현재 장면의 측점 ID"
    if any(
        p["geometry"]["type"] != "point"
        or p["vertical"]["status"] != "known"
        or p["vertical"]["z_min_m"] is None
        or p["vertical"]["z_min_m"] != p["vertical"]["z_max_m"]
        for p in points
    ):
        return None, "같은 기준면에서 측정한 각 측점의 단일 표고"
    xy = tuple(tuple(p["geometry"]["coordinates"]) for p in points)
    z = tuple(p["vertical"]["z_min_m"] for p in points)
    a, b = sub(xy[1], xy[0]), sub(xy[2], xy[0])
    det = cross(a, b)
    if abs(det) < EPS:
        return None, "일직선이 아닌 세 지형 측점"
    dz1, dz2 = z[1] - z[0], z[2] - z[0]
    grad = ((dz1 * b[1] - dz2 * a[1]) / det, (a[0] * dz2 - b[0] * dz1) / det)
    refs = set(spec["evidence_ids"]).union(*(p["evidence_ids"] for p in points))
    return Face(tuple(spec["sample_ids"]), xy, z, grad, refs), None


def valid_surface(db, faces, terrain):
    # T-junctions, gaps, overlaps or a changed footprint require a new survey mesh.
    row = db.execute(
        """WITH faces AS (
      SELECT ST_GeomFromGeoJSON(g) AS f FROM jsonb_array_elements(%s) g),
      mesh AS (SELECT ST_UnaryUnion(ST_Collect(f)) AS g,SUM(ST_Area(f)) AS area FROM faces)
      SELECT ST_Equals(g,ST_GeomFromGeoJSON(%s)) AND abs(ST_Area(g)-area)<1e-7 AS ok FROM mesh""",
        (Jsonb([geojson(f.shape) for f in faces]), Jsonb(geojson(terrain["geometry"]))),
    ).fetchone()
    if not row["ok"]:
        return False
    owner = {}
    edges = defaultdict(int)
    for f in faces:
        for i, p in enumerate(f.xy):
            if owner.setdefault(p, (f.ids[i], f.levels[i])) != (f.ids[i], f.levels[i]):
                return False
            edges[tuple(sorted((p, f.xy[(i + 1) % 3])))] += 1
    for (a, b), count in edges.items():
        if count > 2:
            return False
        if count == 1 and any(
            p != a
            and p != b
            and abs(cross(sub(p, a), sub(b, a))) < EPS
            and min(a[0], b[0]) - EPS <= p[0] <= max(a[0], b[0]) + EPS
            and min(a[1], b[1]) - EPS <= p[1] <= max(a[1], b[1]) + EPS
            for p in owner
        ):
            return False
    return True


def drain_hit(face, a, b, drains, tolerance):
    length = dist(a, b)
    hits = []
    for d in drains:
        pt = d["geometry"]["coordinates"]
        ab = sub(b, a)
        u = (
            min(1, max(0, sum((pt[i] - a[i]) * ab[i] for i in (0, 1)) / (length**2)))
            if length
            else 0
        )
        q = tuple(a[i] + u * ab[i] for i in (0, 1))
        if dist(pt, q) <= tolerance + EPS:
            hits.append((u, d["entity_id"], q))
    return min(hits) if hits else None


def streamline(start, faces, neighbours, incident, drains, tolerance):
    face = start
    points = [face.center]
    visited = set()
    crossed = []
    for _ in range(len(faces) * 4 + 3):
        at = points[-1]
        signature = (face.ids, tuple(round(c, 8) for c in at))
        if signature in visited:
            return points, None, "경계에서 흐름 방향 미확인", crossed
        visited.add(signature)
        crossed.append(face)
        hit = face.exit(at)
        if not hit:
            return points, None, "수평면 또는 국소 저점", crossed
        end, i = hit
        captured = drain_hit(face, at, end, drains, tolerance)
        if captured:
            _, drain, q = captured
            if dist(q, at) > EPS:
                points.append(q)
            return points, drain, "집수구 평면 포착 범위 도달", crossed
        points.append(end)
        a, b = face.xy[i], face.xy[(i + 1) % 3]
        others = [f for f in neighbours[tuple(sorted((a, b)))] if f is not face]
        vertex = next((p for p in (a, b) if dist(p, end) < EPS), None)
        adjoining = incident[vertex] if vertex else others
        candidates = [f for f in adjoining if f is not face and f.exit(end)]
        if candidates:
            face = max(candidates, key=lambda f: hypot(*f.grad))
            continue
        if not others and vertex is None:
            return points, None, "분석 구역 경계로 유출", crossed
        lower = [
            p
            for f in (incident[vertex] if vertex else [face])
            for p in f.xy
            if (vertex or p in (a, b)) and f.altitude(p) < face.altitude(end) - EPS
        ]
        if not lower:
            return points, None, "국소 저점 또는 평탄한 골선", crossed
        dest = min(
            lower,
            key=lambda p: next(
                f.altitude(p) for f in (incident[vertex] if vertex else [face]) if p in f.xy
            ),
        )
        edgeface = next(f for f in (incident[vertex] if vertex else [face]) if dest in f.xy)
        captured = drain_hit(edgeface, end, dest, drains, tolerance)
        if captured:
            _, drain, q = captured
            points.append(q)
            return points, drain, "골선을 따라 집수구 평면 포착 범위 도달", crossed
        points.append(dest)
        enter = [f for f in incident[dest] if f.exit(dest)]
        if not enter:
            return points, None, "국소 저점 또는 구역 경계", crossed
        face = max(enter, key=lambda f: hypot(*f.grad))
    return points, None, "경계에서 흐름 방향 미확인", crossed


def drainage(db, project, docs):
    cfg = docs["analysis_profile"].get("drainage", {})
    objects = {e["entity_id"]: e for e in docs["scene"]["entities"]}
    areas = defaultdict(list)
    for facet in cfg.get("facets", []):
        areas[facet["terrain_entity_id"]].append(facet)
    refs = set(cfg.get("evidence_ids", []))
    terrain_ids = list(areas) or [eid for eid, e in objects.items() if e["kind"] == "terrain"]
    drains = [
        objects[d]
        for d in cfg.get("drain_entity_ids", [])
        if d in objects and objects[d]["geometry"]["type"] == "point"
    ]
    frame_datum = docs["frame"].get("vertical_datum")
    datum = cfg.get("vertical_datum") or frame_datum
    results = []
    for tid in terrain_ids or [None]:
        terrain = objects.get(tid)
        ids = [tid] if terrain else []
        terrain_refs = refs | set((terrain or {}).get("evidence_ids", []))
        missing = []
        faces = []
        for spec in areas.get(tid, []):
            face, error = face_from(spec, objects)
            if error:
                missing.append(error)
            else:
                faces.append(face)
                terrain_refs.update(face.refs)
        registration = docs.get("cad_registration")
        sample_ids = {eid for f in faces for eid in f.ids}
        if registration and registration.needs_controls([*ids, *sample_ids]):
            from .cad_registration import REGISTRATION_INPUT

            missing.append(REGISTRATION_INPUT)
            ids.extend(sorted(sample_ids))
        if not datum:
            missing.append("공통 지표 표고 기준면")
        if frame_datum and cfg.get("vertical_datum") and frame_datum != datum:
            missing.append(f"장면 표고 기준 {frame_datum}과 측량 기준 {datum} 사이의 검증된 변환")
        if not faces or not terrain or terrain["geometry"]["type"] != "polygon":
            missing.append("지형 범위와 표고가 있는 삼각 측량망")
        elif not valid_surface(db, faces, terrain):
            missing.append("지형 경계를 빈틈·중복 없이 덮는 일치하는 삼각 측점")
        if missing:
            results.append(
                feature(
                    "slope_pct",
                    "지표 경사",
                    None,
                    "%",
                    "100 × |∇z|",
                    entity_ids=ids,
                    geometry=(terrain or {}).get("geometry"),
                    evidence_ids=terrain_refs,
                    missing=missing,
                )
            )
            continue
        neighbours = defaultdict(list)
        incident = defaultdict(list)
        for f in faces:
            for i, p in enumerate(f.xy):
                neighbours[tuple(sorted((p, f.xy[(i + 1) % 3])))].append(f)
                incident[p].append(f)
        for i, f in enumerate(faces):
            grade = hypot(*f.grad)
            notes = [f"표고 기준 {datum}. 세 측점 사이를 평면으로 보간한다."]
            common = {
                "entity_ids": [tid, *f.ids],
                "evidence_ids": terrain_refs,
                "geometry": f.shape,
                "assumptions": notes,
                "identity": i,
            }
            results.append(
                feature(
                    "slope_pct",
                    f"지형면 {i + 1} 경사",
                    100 * grade,
                    "%",
                    "z = ax + by + c, 경사 = 100 × √(a²+b²)",
                    **common,
                )
            )
            results.append(
                feature(
                    "downhill_bearing_deg",
                    f"지형면 {i + 1} 하강 방향",
                    degrees(atan2(-f.grad[0], -f.grad[1])) % 360 if grade > EPS else None,
                    "deg",
                    "로컬 +Y에서 시계 방향으로 측정한 −∇z 방향",
                    missing=[] if grade > EPS else ["수평면에서 흐름 방향을 정할 세부 표고"],
                    **common,
                )
            )
            path, drain, reason, crossed = streamline(
                f, faces, neighbours, incident, drains, cfg["capture_tolerance_m"]
            )
            location = (
                {"type": "polyline", "coordinates": path}
                if len(path) > 1
                else {"type": "point", "coordinates": path[0]}
            )
            ids = [tid, *dict.fromkeys(v for face in crossed for v in face.ids)]
            if drain:
                ids.append(drain)
            flow = {
                "entity_ids": ids,
                "geometry": location,
                "evidence_ids": terrain_refs | set(objects[drain]["evidence_ids"] if drain else []),
                "assumptions": notes
                + [reason, "삼각면 중심에서 추적한 대표 흐름선. 집수구 연결은 평면 위치 대조."],
                "identity": i,
            }
            if registration and registration.needs_controls([*ids, *(d["entity_id"] for d in drains)]):
                # The nearest or captured inlet may change after alignment.
                flow["entity_ids"] = list(dict.fromkeys([*ids, *(d["entity_id"] for d in drains)]))
                flow["evidence_ids"].update(e for d in drains for e in d["evidence_ids"])
            indeterminate = "미확인" in reason or (grade <= EPS and drain is None)
            results.append(
                feature(
                    "flow_path_m",
                    f"지형면 {i + 1} 지표 흐름",
                    None if indeterminate else sum(dist(a, b) for a, b in itertools.pairwise(path)),
                    "m",
                    "각 면의 하강 벡터를 따라 경계·골선에서 다음 면으로 연결",
                    missing=["흐름 방향을 정할 세부 지표면"] if indeterminate else [],
                    **flow,
                )
            )
            results.append(
                feature(
                    "drain_connection",
                    f"지형면 {i + 1} 집수구 연결",
                    int(drain is not None) if drains and not indeterminate else None,
                    "count",
                    f"흐름선이 집수구의 포착 거리 {cfg['capture_tolerance_m']:g} m 안에 진입하는지 확인",
                    missing=([] if drains else ["집수구 위치"])
                    + (["흐름 방향을 정할 세부 지표면"] if indeterminate else []),
                    **flow,
                )
            )
        for p, adj in incident.items():
            f = adj[0]
            idx = f.xy.index(p)
            z = f.levels[idx]
            levels = [v for a in adj for v in a.levels]
            if min(levels) >= z - EPS and max(levels) > z + EPS:
                results.append(
                    feature(
                        "low_point_z_m",
                        "인접 측점보다 낮은 지점",
                        z,
                        "m",
                        "인접 삼각면의 모든 측점 표고와 비교",
                        entity_ids=[tid, f.ids[idx]],
                        geometry={"type": "point", "coordinates": p},
                        evidence_ids=terrain_refs,
                        assumptions=[
                            "경계의 낮은 측점은 외부로 유출될 수 있다. 침수량은 계산하지 않았다."
                        ],
                    )
                )
    results.append(
        feature(
            "hydraulic_capacity",
            "강우·관거 용량 검토",
            None,
            "L/s",
            "지표 흐름과 별도로 유출량·관거 통수능 비교에 필요한 자료",
            entity_ids=[e["entity_id"] for e in drains],
            geometry=drains[0]["geometry"] if drains else None,
            evidence_ids=refs,
            missing=[
                "강우 강도·지속시간",
                "기여 유역과 유출계수",
                "집수구 유입 성능과 관거 단면·경사·조도·통수능",
            ],
            assumptions=["현재 지표 분석 범위는 경사·흐름 경향·저점과 집수구 위치이다."],
        )
    )
    return results
