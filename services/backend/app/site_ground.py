"""Read-only landscape evidence in the registered plan frame.

Only model-space geometry is placed. Paper and model tables remain independent
evidence; neither controls the scale or duplicates the model-space quantities.
"""

import math
import re
from collections import Counter, defaultdict
from pathlib import Path

import ezdxf
from shapely.errors import GEOSException

from .adapters.dxf import Unsupported
from .site_editions import CURRENT
from .site_facilities import read_plan
from .site_regions import area as _area
from .site_regions import read_region

_KIND = {
    "자연": "natural",
    "인공": "artificial",
    "관목": "shrub",
    "지피": "groundcover",
    "초화": "groundcover",
}
# Known record up to the dimension string, without the leading application ID.
_PLANT_TAGS = (
    1000,
    1000,
    1040,
    1005,
    1005,
    1070,
    1000,
    1000,
    1000,
    1000,
    1000,
    1040,
    1040,
    1040,
    1040,
    1070,
    1070,
    1000,
)


def _kind(layer):
    return next((kind for term, kind in _KIND.items() if term in layer), None)


def _numbers(tables):
    for space in tables:
        cells = list(space.query("TEXT"))
        totals, subtotals = [], []
        for e in cells:
            heading = re.sub(r"\s+", "", e.dxf.text)
            if heading not in {"소계", "합계"}:
                continue
            x, y, _ = e.dxf.insert
            right = [
                t
                for t in cells
                if t.dxf.insert.x > x
                and abs(t.dxf.insert.y - y) <= e.dxf.height * 0.5
                and re.fullmatch(r"\d[\d,]*(?:\.\d+)?", t.dxf.text.strip())
            ]
            if right:
                value = min(right, key=lambda t: t.dxf.insert.x)
                (totals if heading == "합계" else subtotals).append(
                    (
                        e.dxf.handle,
                        value.dxf.handle,
                        float(value.dxf.text.replace(",", "")),
                    )
                )
        yield from totals or subtotals


def _green(doc, matrix, notes, *, reader_version=CURRENT):
    m = doc.modelspace()
    outlines = defaultdict(list)
    nested = {}
    for hatch in m.query("HATCH"):
        kind = _kind(hatch.dxf.layer)
        if kind not in ("artificial", "natural") or "녹지" not in hatch.dxf.layer:
            continue
        handles = []
        for loop in hatch.paths:
            for handle in loop.source_boundary_objects:
                boundary = doc.entitydb.get(handle)
                if boundary and _kind(boundary.dxf.layer) == kind:
                    handles.append(handle)
        if len(handles) == 1 and len(hatch.paths) == 1:
            outlines[handles[0]].append(hatch.dxf.handle)
        elif handles:
            # An associated interior boundary is a potential hole, never
            # another green-space item. Retain the hatch's island policy.
            nested.setdefault(tuple(sorted(set(handles))), hatch)
    # Unreferenced swatches, including those sharing the green-space layer,
    # are not extra planting areas. Key repeated associations by the source.
    markers = [e for e in m.query("INSERT") if "번호" in e.dxf.layer and e.attribs]
    areas = []
    for refs, source in nested.items():
        kind = _kind(source.dxf.layer)
        try:
            areas.append(
                _area(
                    source,
                    "green",
                    kind,
                    "자연지반" if kind == "natural" else "인공지반",
                    matrix,
                    refs=refs,
                    reader_version=reader_version,
                )
            )
        except (Unsupported, GEOSException):
            notes.append(f"녹지 {source.dxf.handle} 내부 경계 해석 보류")
        for key in refs:
            outlines.pop(key, None)
    for handle, hatches in outlines.items():
        edge = doc.entitydb[handle]
        kind = _kind(edge.dxf.layer)
        title = "자연지반" if kind == "natural" else "인공지반"
        try:
            area = _area(
                edge,
                "green",
                kind,
                title,
                matrix,
                refs=hatches,
                reader_version=reader_version,
            )
        except (Unsupported, GEOSException):
            notes.append(f"녹지 {handle} 경계 해석 보류")
            continue
        areas.append(area)
        if edge.dxftype() == "ELLIPSE" and markers:
            p = edge.dxf.center
            chosen = min(markers, key=lambda m: m.dxf.insert.distance(p))
            key = chosen.attribs[0]
            area["refs"].extend([chosen.dxf.handle, key.dxf.handle])
            notes.append(
                f"타원 {handle} {area['area_m2']:.2f}㎡ 인접 표기 {key.dxf.text}번({chosen.dxf.handle}). 표 산정 범위는 미확인입니다."
            )
    if not areas:
        notes.append(
            "구적도에서 연계된 녹지를 찾지 못했습니다. 판본과 레이어를 확인하세요."
        )
        return areas
    total = math.fsum(a["area_m2"] for a in areas if a["area_m2"] is not None)
    display = sum(a["display_m2"] for a in areas)
    notes.append(
        f"녹지 연계 원문 {len(areas)}개 · 곡선 반영 {total:,.2f}㎡ · 표시 조각 {sum(len(a['polygons']) for a in areas)}개 {display:,.2f}㎡. HATCH는 별도 합산하지 않습니다."
    )
    for title, spaces in [
        ("모형", [m]),
        ("종이", [s for s in doc.layouts if s.name != "Model"]),
    ]:
        rows = list(_numbers(spaces))
        if rows:
            amount = sum(q for _, _, q in rows)
            labels = " · ".join(f"{t}/{h}" for t, h, _ in rows)
            notes.append(
                f"녹지 {title} 공간 표 {amount:,.2f}㎡ · 도형 대비 {amount - total:+,.2f}㎡ ({labels})."
            )
    return areas


def _records(entity):
    if entity.xdata:
        for tags in entity.xdata.data.values():
            yield tags[1:]


def _plant_record(hatch):
    rows = []
    for tags in _records(hatch):
        if tuple(t.code for t in tags[: len(_PLANT_TAGS)]) != _PLANT_TAGS:
            continue
        values = [t.value for t in tags]
        group, quantity, species, spec = values[0], values[2], values[6], values[17]
        if (
            group
            and species
            and spec
            and math.isfinite(quantity)
            and quantity == int(quantity)
            and 0 < quantity < 2**31
        ):
            rows.append((group, int(quantity), species.strip(), spec.strip()))
    return rows[0] if len(rows) == 1 else None


def _schedule(doc):
    rows = defaultdict(list)
    for layout in doc.layouts:
        if layout.name == "Model":
            continue
        texts = list(layout.query("TEXT"))
        for spec in texts:
            if not re.match(
                r"^(?:H\d|\d+(?:\.\d+)?\s*cm)", spec.dxf.text, re.IGNORECASE
            ):
                continue
            y = spec.dxf.insert.y
            same = sorted(
                [e for e in texts if abs(e.dxf.insert.y - y) < 0.5 * spec.dxf.height],
                key=lambda e: e.dxf.insert.x,
            )
            i = same.index(spec)
            if not i or i + 2 >= len(same):
                continue
            name, unit, qty = same[i - 1], same[i + 1], same[i + 2]
            value = qty.dxf.text.replace(",", "").strip()
            if unit.dxf.text.strip() in {"주", "본"} and value.isdigit():
                # Keep adjacent numeric columns as separate references. Equal
                # quantities in two columns never imply twice the planting.
                refs = [v.dxf.handle for v in (name, spec, unit, qty)]
                counts = {int(value)}
                if i + 3 < len(same):
                    peer = same[i + 3]
                    peer_value = peer.dxf.text.replace(",", "").strip()
                    if peer_value.isdigit():
                        refs.append(peer.dxf.handle)
                        counts.add(int(peer_value))
                rows[(name.dxf.text.strip(), spec.dxf.text.strip().casefold())].append(
                    (int(value) if len(counts) == 1 else None, refs)
                )
    return rows


def _planting(doc, matrix, notes, *, reader_version=CURRENT):
    links = defaultdict(list)
    for e in doc.modelspace().query("TEXT LEADER"):
        for tags in _records(e):
            if tags and tags[0].code == 1000:
                links[tags[0].value].append(e)
    schedule = _schedule(doc)
    missing = Counter()
    counts = Counter()
    grouped = Counter()
    areas = []
    by_boundary = {}
    for hatch in doc.modelspace().query("HATCH"):
        kind = _kind(hatch.dxf.layer)
        if kind not in {"shrub", "groundcover"}:
            continue
        record = _plant_record(hatch)
        if not record:
            notes.append(f"식재 HATCH {hatch.dxf.handle} 수량·규격 XDATA 검토 필요")
            continue
        group, qty, label, spec = record
        unit = "주" if kind == "shrub" else "본"
        refs = [
            h
            for path in hatch.paths
            for h in path.source_boundary_objects
            if doc.entitydb.get(h)
        ]
        source = tuple(sorted(set(refs)))
        if source in by_boundary:
            notes.append(
                f"동일한 식재 원경계의 HATCH {hatch.dxf.handle}는 {by_boundary[source]}와 중복 검토가 필요해 추가 집계를 보류합니다."
            )
            continue
        refs.extend(t.dxf.handle for t in links[group])
        key = (label, spec.casefold())
        if len(schedule.get(key, [])) == 1:
            refs.extend(schedule[key][0][1])
        height = re.search(r"(?:^|[x×*])H([0-9]+(?:\.[0-9]+)?)", spec, re.IGNORECASE)
        try:
            area = _area(
                hatch,
                "planting",
                kind,
                label,
                matrix,
                refs=refs,
                reader_version=reader_version,
                qty=qty,
                unit=unit,
                spec=spec,
                height=float(height[1]) if height and float(height[1]) > 0 else None,
            )
        except (Unsupported, GEOSException):
            notes.append(f"식재 {hatch.dxf.handle} 경계 검토 필요 · 집계 보류")
            continue
        areas.append(area)
        if source:
            by_boundary[source] = hatch.dxf.handle
        if len(source) == 1 and len(hatch.paths) == 1 and area["area_m2"] is not None:
            try:
                source_area = read_region(
                    doc.entitydb[source[0]], matrix, reader_version=reader_version
                ).area
                if source_area is not None and not math.isclose(
                    source_area, area["area_m2"], rel_tol=1e-8, abs_tol=1e-6
                ):
                    notes.append(
                        f"식재 HATCH {hatch.dxf.handle}와 연결 경계 {source[0]}의 곡선 면적 차 {abs(source_area - area['area_m2']):.4f}㎡. HATCH로 표시하고 면적 확정은 보류합니다."
                    )
            except (Unsupported, GEOSException):
                notes.append(f"식재 원경계 {source[0]} 해석 보류. HATCH만 표시합니다.")
        counts[kind] += 1
        grouped[key] += qty
        if not any(e.dxftype() == "TEXT" for e in links[group]):
            missing[kind] += qty
    for kind, name, unit in (("shrub", "관목", "주"), ("groundcover", "지피", "본")):
        rows = [a for a in areas if a["kind"] == kind]
        if rows:
            notes.append(
                f"{name} {counts[kind]}구역 · XDATA {sum(a['quantity'] for a in rows):,}{unit} · 연결 문자 없는 {missing[kind]:,}{unit} 포함. 개별 식재 위치는 미확인입니다."
            )
    if areas:
        matched = sum(
            len(schedule.get(k, [])) == 1 and schedule[k][0][0] == v
            for k, v in grouped.items()
        )
        notes.append(
            f"식재 수량표 종·규격별 일치 {matched}/{len(grouped)} · 나머지는 검토 보류. 표시 형상을 보정한 구역 {sum(a['repaired'] for a in areas)}개."
        )
    return areas


def read_ground(
    base: Path,
    green: Path,
    planting: Path,
    facility: Path,
    matrix: list[float],
    *,
    reader=ezdxf.readfile,
    evidence=None,
    annex=None,
    reader_version=CURRENT,
) -> dict:
    if (
        len(matrix) != 9
        or not all(map(math.isfinite, matrix))
        or list(matrix[-3:]) != [0, 0, 1]
    ):
        raise ValueError("CAD_UNITS_REQUIRED")
    a, b, _, c, d = matrix[:5]
    scale = math.hypot(a, c)
    if (
        not scale
        or not math.isclose(scale, math.hypot(b, d), rel_tol=1e-8)
        or abs(a * b + c * d) > scale**2 * 1e-8
    ):
        raise ValueError("CAD_UNITS_REQUIRED")
    notes = []
    sheet = reader(green)
    areas = _green(sheet, matrix, notes, reader_version=reader_version)
    if evidence is not None:
        evidence.green(sheet, areas)
    del sheet
    areas += _planting(reader(planting), matrix, notes, reader_version=reader_version)
    plan = read_plan(
        reader(base),
        reader(facility),
        matrix,
        notes,
        reader_version=reader_version,
        evidence=evidence,
        annex=annex,
        render=evidence is not None,
    )
    areas += plan.pop("areas")
    notes.append(
        "원문 면적은 부호 있는 곡선을 반영합니다. 표시 면은 호 시위 오차 0.002m 이내로 나누고 자기 접촉을 분리합니다. 실측 또는 확정 수량 근거로 쓰지 않습니다."
    )
    return dict(areas=areas, ground_notes=notes, **plan)
