"""Keep entrance name, green, nearby contours and access symbols separate."""

import math
import re

from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon

from .adapters.exterior_plan import _project
from .annex_blocks import blocks
from .annex_direction import directions
from .annex_ink import key, relate
from .exterior_distance import _closest
from .exterior_geometry import flatten

_GUARD = re.compile(
    r"경비(?:실|초소)|관리초소|수위실|guard(?:house|post)|securityoffice", re.IGNORECASE
)
_DOWN = re.compile(r"^(?:DN|UP|DOWN|내려감|올라감)$", re.IGNORECASE)
_RIM = re.compile(
    r"(?:^|[-_ ])(?:con|ele|wall|outline)(?:$|[-_ ])|벽체|외곽|구조", re.IGNORECASE
)
_ROUTE = re.compile(r"계획|plan|pave|접근|보행|동선|approach|core", re.IGNORECASE)

# Discovery distances in calibrated metres. Never snapping tolerances.
NAME_REACH = 5.0
GATE_GUIDE = 4.0
GATE_REACH = 7.0
NESTED_GUIDE = 2.5


def _label_hits(collector, model):
    guard, down = [], []
    for e in model.query("TEXT MTEXT"):
        t = e.plain_text().strip()
        name = re.sub(r"\s+", "", t)
        marker = bool(_GUARD.search(name))
        if not marker and not _DOWN.fullmatch(name):
            continue
        row = collector.placed(e, collector.matrix, "label", t[:120])
        if row:
            (guard if marker else down).append(collector.add(row))
        if len(guard) + len(down) > 128:
            raise ValueError("출입부 문자 대조 한도 초과")
    return guard, down


def _outside(entity, matrix, box):
    if entity.dxftype() == "LINE":
        p, q = entity.dxf.start, entity.dxf.end
        pts = [_project(matrix, p), _project(matrix, q)]
    elif (
        entity.dxftype() == "LWPOLYLINE"
        and not entity.has_arc
        and entity.dxf.extrusion.z == 1
    ):
        pts = [_project(matrix, p) for p in entity.get_points("xy")]
    else:
        return False
    if not pts:
        return True
    left, south, right, north = box
    return (
        all(p[0] < left for p in pts)
        or all(p[0] > right for p in pts)
        or all(p[1] < south for p in pts)
        or all(p[1] > north for p in pts)
    )


def _index(model, collector, labels):
    windows = [
        (x - 16, y - 16, x + 16, y + 16)
        for label in labels
        for x, y in [label["label"]["point"]]
    ]
    guides, records = [], []
    for e in model.query("LINE ARC CIRCLE LWPOLYLINE"):
        layer = e.dxf.layer
        potential = _ROUTE.search(layer) and "hatch" not in layer.lower()
        if not potential and all(_outside(e, collector.matrix, box) for box in windows):
            continue
        row = collector.placed(e, collector.matrix, "approach", "진입부 주변 원선")
        if not row:
            continue
        geom = LineString(row["points"])
        if potential:
            guides.append((row, geom))
        if windows:
            records.append((row, geom))
        if len(records) > 16000 or len(guides) > 16000:
            raise ValueError("출입부 원선 대조 한도 초과")
    return records, guides


class _GateIndex:
    def __init__(self, guides):
        self.guides = guides
        self.gates = []
        self.curb = {}

    def possible(self, e, m):
        return any(
            not _outside(
                e, m, (a - GATE_REACH, b - GATE_REACH, c + GATE_REACH, d + GATE_REACH)
            )
            for a, b, c, d in [s.bounds for s in self.gates]
        )

    def near_guide(self, shape, *, extend=False):
        # Test the placed geometry. An insertion can be hundreds of metres
        # away from the actual close endpoint.
        if not extend and not any(g.distance(shape) <= GATE_REACH for g in self.gates):
            return None
        best = min(
            ((s.distance(shape), row) for row, s in self.curb.values()),
            key=lambda pair: pair[0],
            default=None,
        )
        return best if extend or (best and best[0] <= NESTED_GUIDE) else None


def _enclosures(collector, note, records, index):
    text = note["label"]
    center, origin = Point(text["point"]), Point(text["insert"])
    note["notes"].append(
        "독립 문자 · 위치만으로 인접 윤곽이나 녹지에 명칭을 배정하지 않습니다."
    )
    candidates = []
    for row, shape in records:
        src = row["source"]
        if (
            src["closed"]
            and _RIM.search(src["layer"])
            and row.get("area_m2", 0) > 0
            and min(center.distance(shape), origin.distance(shape)) <= NAME_REACH
        ):
            candidates.append((row, Polygon(shape.coords)))
    if len(candidates) > 64:
        collector.warnings.add(note["path"] + " · 인접 윤곽 다수, 관계 보류")
        return
    for item, region in candidates:
        item["category"] = "enclosure"
        item["title"] = "문자 인접 윤곽 · " + item["source"]["layer"]
        item["notes"].append("인접 윤곽의 용도·높이 미확인")
        collector.add(item)
        for a, role in ((center, "정렬점"), (origin, "삽입점")):
            side = (
                "내부" if region.contains(a) else "경계" if region.covers(a) else "외부"
            )
            relate(note, item, f"{role} {side} · 경계까지", a.distance(region.boundary))
        inside = False
        for other, outer in candidates:
            if outer.area > region.area and outer.covers(region):
                relate(
                    item,
                    other,
                    "안팎 윤곽 간격",
                    region.boundary.distance(outer.boundary),
                )
                inside = True
        for line, path in records:
            kind = line["source"]["kind"]
            if line is item or any(line is s for s, _ in candidates):
                continue
            if (
                kind == "LINE"
                and region.covers(path.centroid)
                and all(
                    min(math.dist(pt, q) for q in item["points"]) < 1e-6
                    for pt in line["points"]
                )
                and not path.within(region.boundary)
                and path.length > 0
            ):
                line["category"] = "diagonal"
                line["title"] = "내부 대각선 · " + item["source"]["layer"]
                line["notes"].append(
                    "모서리를 잇는 원선 · 벽체·문으로 해석하지 않습니다."
                )
                relate(collector.add(line), item, "내부 대각선")
            elif (
                kind == "LWPOLYLINE"
                and line.get("area_m2")
                and not inside
                and path.length < 4 * region.length
                and path.distance(region.boundary) < 1e-6
            ):
                line["category"] = "flank"
                line["title"] = "인접한 별도 윤곽"
                relate(
                    collector.add(line),
                    item,
                    "윤곽 인접",
                    region.boundary.distance(path),
                )
        if inside:
            continue
        index.gates.append(region)
        for guide, path in index.guides:
            if guide is item or guide["source"]["closed"]:
                continue
            distance = region.distance(path)
            if distance <= GATE_GUIDE:
                relate(collector.add(guide), item, "진입부 주변 선과 윤곽", distance)
                index.curb[key(guide)] = (guide, path)


def access(collector, doc):
    model = doc.modelspace()
    guard, down = _label_hits(collector, model)
    records, guides = _index(model, collector, guard + down)
    index = _GateIndex(guides)
    if records:
        tree = STRtree([shape for _, shape in records])

        def nearby(row, radius):
            point = Point(row["label"]["point"])
            return [
                records[i]
                for i in sorted(tree.query(point, predicate="dwithin", distance=radius))
            ]

        for note in guard:
            _enclosures(collector, note, nearby(note, 16), index)
        for note in down:
            directions(collector, note, nearby(note, 12))
    blocks(collector, doc, index)
    return guard


def green_names(labels, greens):
    for entry in greens:
        edges = entry["source"]["edges"]
        if (
            not labels
            or entry["drawing"] != "green"
            or not edges
            or any("major" in e for e in edges)
        ):
            continue
        ring = [v for i, e in enumerate(edges) for v in flatten(e)[int(i > 0) :]]
        if len(ring) < 4 or math.dist(ring[0], ring[-1]) > 1e-7:
            continue
        polygon = Polygon(ring)
        if not polygon.is_valid:
            continue
        for r in labels:
            for field, tag in (("insert", "삽입점"), ("point", "정렬점")):
                p = Point(r["label"][field])
                xy = r["label"][field]
                gap = min(math.dist(_closest(edge, xy), xy) for edge in edges)
                if not polygon.covers(p) and gap > 0.0001:
                    continue
                relation = "녹지 내부" if gap > 0.0001 else "녹지 경계 근접 · 안팎 보류"
                r["links"].append(
                    {
                        "target": "green/" + entry["path"],
                        "relation": tag + " " + relation + " · 경계까지",
                        "distance_m": gap,
                    }
                )
