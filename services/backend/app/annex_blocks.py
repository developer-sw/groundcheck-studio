"""Select whole independent details and near-gate children by placed ink."""

import math
import re
from collections import defaultdict
from itertools import combinations

from shapely.geometry import LineString
from shapely.ops import unary_union

from .annex_ink import PATH_TYPES, compose, placements, relate

_FURNITURE = re.compile("가구|집기|furn|fixture", re.IGNORECASE)
_OPENING = re.compile("문[-_ ]*창|개구|창호|door|win(?:dow)?", re.IGNORECASE)
_FINISH = re.compile("마감|fnsh|finish", re.IGNORECASE)
_ENTRY = re.compile("진입|시설|신호|출입|signal|access|gate", re.IGNORECASE)


def _classify(doc, gate):
    independent = set()
    reachable = set()
    nesting = []
    for block in doc.blocks:
        if not block.is_block_layout or block.block.is_xref:
            continue
        name = block.name.casefold()
        layers = {e.dxf.layer for e in block}
        if any(_FURNITURE.search(v) for v in layers) and any(
            _OPENING.search(v) for v in layers
        ):
            independent.add(name)
            reachable.add(name)
        if gate and any(_ENTRY.search(v) for v in layers):
            reachable.add(name)
        nesting.extend((name, r.dxf.name.casefold()) for r in block.query("INSERT"))
    for _ in range(16):
        past = len(reachable)
        reachable.update(k for k, v in nesting if v in reachable)
        if len(reachable) == past:
            break
    return independent, reachable


def _detail(collector, items, frame, guides):
    """Do not construct a footprint from a bounding rectangle."""
    equal = defaultdict(list)
    finish = []
    for item, shape in items:
        collector.add(item, frame)
        item["category"] = "detail"
        item["title"] = "독립 블록 · " + item["source"]["layer"]
        item["notes"].append("원도 내부 형상 · 레이어명만으로 시설 용도·높이 미확인")
        if item["length_m"] < 0.001:
            item["notes"].append("1 mm 미만 원선 · 확대 또는 같은 배치 목록에서 대조")
        if item["source"]["kind"] == "LINE":
            if _FINISH.search(item["source"]["layer"]):
                finish.append((item, shape))
            equal[tuple(map(tuple, item["points"]))].append(item)
    for group in equal.values():
        if len(group) > 32:
            collector.warnings.add(
                frame["path"] + " · 동일 선 다수, 배치 목록에서 확인"
            )
            continue
        for a, b in combinations(group, 2):
            relate(a, b, "동일 순서의 원선 · 개별 기록", 0)
    if len(finish) > 96:
        collector.warnings.add(frame["path"] + " · 마감선 간격 대조 한도")
    else:
        for (a, g), (b, h) in combinations(finish, 2):
            gap = g.distance(h)
            if not 1e-8 < gap < 4:
                continue
            p, q = (complex(*v) for v in a["points"])
            if abs(q - p) > 1e-9 and all(
                abs(((complex(*v) - p) / (q - p)).imag) * abs(q - p) < 1e-7
                for v in b["points"]
            ):
                relate(a, b, "일직선 마감선 사이 · 문 폭 미확인", gap)
    if items:
        outline = unary_union([g for i, g in items])
        for src, g in guides:
            gap = outline.distance(g)
            if gap <= 0.02:
                peer, _ = min(items, key=lambda e: g.distance(e[1]))
                relate(collector.add(src), peer, "독립 배치 인접 원선", gap)


def _adjacent_ends(row, guide, index):
    # An access line can break exactly at a symbol endpoint. The nearest
    # line alone may obscure the adjacent segment. Compare finite endpoints
    # without snapping, using a 1 mm search window only for additional links.
    if row["source"]["closed"]:
        return
    a = row["points"]
    for other, _ in index.curb.values():
        if other is guide or other["source"]["closed"]:
            continue
        b = other["points"]
        gap = min(math.dist(x, y) for x in (a[0], a[-1]) for y in (b[0], b[-1]))
        if gap <= 0.001:
            relate(row, other, "별도 접근선의 끝점과 근접 · 접합 미확인", gap)


def _gate(collector, index, group):
    # Preserve a compact placed symbol as a whole, even when only one of
    # its strokes reaches the approach. Never admit an entire site wrapper.
    if not group:
        return False
    close = [index.near_guide(s) for _, s, _ in group]
    if not any(close):
        return False
    boxes = [s.bounds for _, s, _ in group]
    compact = all(
        max(v[j + 2] for v in boxes) - min(v[j] for v in boxes) <= 8 for j in (0, 1)
    )
    for (item, shape, frame), edge in zip(group, close, strict=True):
        if not edge and compact:
            edge = index.near_guide(shape, extend=True)
        if edge is None:
            continue
        gap, guide = edge
        item["title"] = "진입부 인접 · " + item["source"]["layer"]
        item["category"] = "placed"
        item["notes"].append("누적 배치 후 인접 · 설비 종류·기능과 높이 미확인")
        row = collector.add(item, frame)
        relate(row, guide, "배치 형상에서 접근선까지", gap)
        _adjacent_ends(row, guide, index)
    return True


def blocks(collector, doc, index):
    budget = 4096
    scans = 100000
    independent, reachable = _classify(doc, bool(index.gates))

    def visit(ref, ancestor=None, parent=None, seen=(), inherited=None):
        nonlocal scans, budget
        name = ref.dxf.name.casefold()
        near = bool(index.gates) and (
            inherited is not None or bool(_ENTRY.search(ref.dxf.layer))
        )
        if not near and name not in reachable:
            return
        if name in seen or len(seen) >= 16:
            collector.warnings.add("순환 또는 깊은 블록 · 배치 상세 보류")
            return
        for block, total, frame in placements(doc, ref, budget, ancestor, parent):
            budget -= 1
            scans -= len(block)
            if scans < 0:
                raise ValueError("진입부 배치 탐색 한도 초과")
            m = compose(collector.matrix, total)
            direct = name in independent
            group = [] if inherited is None else inherited
            before = set(collector.warnings)
            rejected = set()
            items = []
            for child in block:
                kind = child.dxftype()
                if kind == "INSERT":
                    visit(child, total, frame, seen + (name,), group if near else None)
                    continue
                if kind not in PATH_TYPES or not (
                    direct or near or index.gates and _ENTRY.search(child.dxf.layer)
                ):
                    continue
                if not direct and not near and not index.possible(child, m):
                    continue
                item = collector.placed(child, m, "placed", "배치 원선", frame=frame)
                if item:
                    items.append((item, LineString(item["points"])))
                else:
                    rejected.update(
                        w
                        for w in collector.warnings - before
                        if w.startswith(child.dxf.handle + " ")
                    )
            if direct:
                _detail(collector, items, frame, index.guides)
            else:
                group.extend((item, shape, frame) for item, shape in items)
                if inherited is None and not _gate(collector, index, group):
                    collector.warnings.difference_update(rejected)

    for ref in doc.modelspace().query("INSERT"):
        visit(ref)
