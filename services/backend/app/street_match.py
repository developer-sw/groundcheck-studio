"""Cross-check records, without equating symbols, bays, locations, sets or pieces."""

import math
import re
from collections import Counter

from shapely import Point, Polygon

from .boundary_math import locate
from .site_canopy import text_anchors
from .source_spatial import project_xy
from .street_book import compact
from .street_ink import _require


def _reference(what, path, method, inside=False):
    return {"type": what, "path": path, "method": method, "inside_detail": inside}


def _contexts(row, leaders, fixtures, features):
    name = compact(row["name"]["text"])
    supporting = {}
    for feature in features:
        supporting[feature["annotation"]["leader"]] = ("street", feature["path"])
    for item in fixtures:
        for ref in item.get("canopy", {}).get("leaders", []):
            supporting[ref["leader"]] = ("symbol", ref["path"])
    for lead in leaders:
        note = compact(lead.get("note_text", ""))
        if name and name in re.split("[:：]", note) and lead["leader"] in supporting:
            category, path = supporting[lead["leader"]]
            row["contexts"].append(
                dict(_reference(category, path, "adjacent_note"), arrow=lead)
            )


def _nearby(features, xy):
    if not features:
        return None
    distance, second, path = None, None, None
    for f in features:
        d = math.dist(f["origin"], xy)
        if distance is None or d < distance:
            second, distance, path = distance, d, f
        elif second is None or d < second:
            second = d
    if distance > math.hypot(path["width_m"], path["depth_m"]) or (
        second is not None and second <= 2 * distance + 0.0001
    ):
        return None
    return path["path"], distance


def _local_labels(base, matrix, leaders, fixtures):
    """Only unique nearby captions in each source. No quantity from a block name."""
    labels = {}
    ambiguous = set()
    arrows = {}
    repeated = set()
    if not fixtures:
        return labels, arrows
    anchors = text_anchors(base.modelspace().query("TEXT"))
    _require((len(anchors) + len(leaders)) * len(fixtures) <= 1000000)
    pattern = r"(?:재활용|쓰레기)보관소(?:[(（]?(\d{1,4})개소[)）]?)?"
    for ent, anchor in anchors.items():
        match = re.fullmatch(pattern, compact(ent.dxf.text))
        if not match:
            continue
        point = project_xy(matrix, [anchor.x, anchor.y])
        candidate = _nearby(fixtures, point)
        if not candidate:
            continue
        path, gap = candidate
        if path in labels:
            ambiguous.add(path)
        labels[path] = {
            "handle": ent.dxf.handle,
            "text": ent.dxf.text.strip(),
            "point": point,
            "count": int(match[1]) if match[1] else None,
            "distance_m": gap,
        }
    for lead in leaders:
        if not re.fullmatch(pattern, compact(lead["text"])):
            continue
        candidate = _nearby(fixtures, lead["tip"])
        if not candidate:
            continue
        path, _ = candidate
        if path in arrows:
            repeated.add(path)
        arrows[path] = lead
    for k in ambiguous:
        labels.pop(k)
    for k in repeated:
        arrows.pop(k)
    return labels, arrows


def _interior(q, tip):
    source = q.get("source_boundary")
    if source:
        signed, _, _ = locate(source, list(tip.coords[0]), 1e-7)
        return signed is not None and signed < 0
    return any(Polygon(p[0], p[1:]).contains(tip) for p in q["polygons"])


def _water(row, areas, arrows):
    for leader in arrows:
        tip = Point(leader["tip"])
        inside = [
            q
            for q in areas
            if q["kind"] == "water" and not q["repaired"] and _interior(q, tip)
        ]
        if len(inside) == 1:
            row["facilities"].append(
                dict(_reference("water", inside[0]["path"], "pointer"), arrow=leader)
            )


def _explain(row, kind, features):
    refs = row["facilities"]
    total = len(refs)
    if row["contexts"]:
        return "하부 주석은 유형 근거입니다. 기호의 개별 배치·분할 수량·실시설계 명세가 필요합니다."
    if not total:
        return "모형 대응 위치 미확인 · 배치 지시나 상세도 필요. 표·문자로 설치 지점을 만들지 않습니다."
    if refs[0]["type"] == "water":
        return "인출점이 든 수경 평면입니다. 한 식의 설비·수직 범위는 상세도 확인이 필요합니다."
    if refs[0]["type"] == "street":
        if features[refs[0]["path"]]["kind"] == "seat_wall":
            return "지시 위치와 평면 폭·면적 대조입니다. 시공 연장·높이는 단면과 산출 기준이 필요합니다."
        bays = sum(len(features[r["path"]]["parts"]) for r in refs)
        support = ""
        if row["legends"]:
            support = "표 기호와 교차선·곡률도 확인하세요. "
        if bays == row["quantity"]:
            support += "칸 수와 표 숫자가 같지만 "
        return (
            f"연속 {total}곳 · {bays}칸. " + support + "칸별 개소 환산은 미확정입니다."
        )
    if kind == "recycle":
        marked = [ref["local"]["count"] for ref in refs if "local" in ref]
        groups = Counter(marked)
        if len(marked) == total and 0 not in groups:
            terms = " + ".join(
                f"{num}×{mult or 1}"
                for mult, num in sorted(groups.items(), key=lambda p: p[0] or 0)
            )
            return f"수량을 적지 않은 주석마다 한 곳 가정 {terms} = {sum(v or 1 for v in marked)}개소. 개소와 set의 환산은 미확정입니다."
        return "배치와 인근 주석이 일대일인지 확인하세요. 표 단위로 환산하지 않습니다."
    inside = sum(r["inside_detail"] for r in refs)
    outside = total - inside
    agreement = (
        "밖의 위치 수와 표 숫자가 같습니다. " if outside == row["quantity"] else ""
    )
    return (
        f"배치 {total}곳 · 상세 중심 안 {inside}, 밖 {outside}. "
        + agreement
        + "상세 경계는 제외 기준이 아닙니다. 발주 범위와 단위를 확인하세요."
    )


def relate(plan, base, facility, matrix, fixtures, areas, leaders, kind_of):
    features = {e["path"]: e for e in plan["features"]}
    bins = [s for s in fixtures if s["kind"] == "recycle"]
    labels, arrows = _local_labels(base, matrix, leaders, bins)
    text = list(facility.modelspace().query("TEXT MTEXT"))
    cost = 0
    for book in plan["books"]:
        copies = Counter(compact(r["name"]["text"]) for r in book["rows"])
        for row in book["rows"]:
            cost += len(text) + len(leaders) + len(fixtures) + len(features)
            _require(cost <= 2000000)
            name = compact(row["name"]["text"])
            kind = kind_of(name)
            row["references"] = [
                t.dxf.handle for t in text if compact(t.plain_text()) == name
            ]
            if copies[name] > 1:
                row["reason"] = "동일 명칭 복수 행 · 규격별 배치 연결 보류"
                continue
            _contexts(row, leaders, fixtures, features.values())
            captions = [a for a in leaders if compact(a["text"]) == name]
            for feature in features.values():
                a = feature["annotation"]
                if compact(a["text"]) == name:
                    row["facilities"].append(
                        dict(_reference("street", feature["path"], "pointer"), arrow=a)
                    )
            if "수경" in name:
                _water(row, areas, captions)
            symbols = {legend["name"] for legend in row["legends"]}
            for item in fixtures:
                if item["kind"] != kind:
                    continue
                path = item["path"]
                insert = base.entitydb.get(path.partition("[")[0])
                same = insert is not None and insert.dxf.name in symbols
                exact = compact(item["label"]) == name
                if not (
                    same
                    or exact
                    or (kind == "recycle" and name in ("재활용보관소", "쓰레기보관소"))
                ):
                    continue
                ref = _reference(
                    "symbol",
                    path,
                    "legend_name" if same else "caption" if exact else "family",
                    item["inside_detail"],
                )
                if path in labels:
                    ref["local"] = labels[path]
                if path in arrows:
                    ref["arrow"] = arrows[path]
                row["facilities"].append(ref)
            row["reason"] = _explain(row, kind, features)
