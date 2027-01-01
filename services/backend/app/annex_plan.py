"""Read-only ancillary facilities from the bound plan set.

Discover by annotation and placed geometry. Names are kept as spatial
candidates and never become a new scene entity, building or tree.
"""

import math
import re
from collections import Counter
from itertools import combinations

from shapely.geometry import LineString, Point, Polygon

from . import route_context, route_plan, site_equipment, site_street, site_surfaces
from .adapters.exterior_plan import _project
from .annex_access import access, green_names
from .annex_distance import compare_band
from .annex_ink import PATH_TYPES, compose, key, occurrence, placements, relate
from .annex_schedule import schedule
from .exterior_geometry import flatten
from .site_editions import ANNEX_VIEW

_COMMUNITY = re.compile(
    r"어린이집|유치원|경로당|보육|노인정|주민공동|주민센터|작은도서관|커뮤니티|"
    r"community|daycare|childcare|senior.?cent",
    re.IGNORECASE,
)
_PLANT_LINE = re.compile(r"(교목|식재|tree|plant).*(line|인출|지시|선)", re.IGNORECASE)
_GUIDE = re.compile(r"계획|plan|pave|접근|보행|동선|approach", re.IGNORECASE)
_CENTER = re.compile(r"(?:^|[-_ ])cen(?:ter)?(?:$|[-_ ])|중심선", re.IGNORECASE)

# Candidate discovery only. These are not thresholds for approval, snapping,
# access clearance or the calibrated transfer tolerance.
NEAR_M = 0.015
APPROACH_M = 3.5


def _possible(block, matrix, labels):
    # Cheap rejection before following hatch associations. Curved or tilted
    # perimeters cannot be rejected by their control-point box.
    for e in block.query("LWPOLYLINE"):
        if len(e) < 3:
            continue
        if e.has_arc or e.dxf.extrusion.z != 1:
            return True
        positions = [_project(matrix, pt) for pt in e.get_points("xy")]
        x, y = zip(*positions, strict=True)
        x0, x1, y0, y1 = min(x), max(x), min(y), max(y)
        if any(
            x0 <= label["label"]["point"][0] <= x1
            and y0 <= label["label"]["point"][1] <= y1
            for label in labels
        ):
            return True
    return False


def _title(item):
    return item["title"].split(" · ")[0]


def _assign(items, labels):
    """Preserve hatch references even when an outer stroke is very close."""
    by_id = {item["source"]["handle"]: item for item in items}
    for item in items:
        if "hatch" not in item:
            continue
        fill = item["hatch"]
        peers = [by_id.get(h) for h in fill["references"]]
        fill["reciprocal"] = bool(peers) and all(
            peer and item["source"]["handle"] in peer.get("reactors", [])
            for peer in peers
        )
        for peer in peers:
            if peer is not None and peer["source"]["kind"] == "LWPOLYLINE":
                peer["category"] = "rim"
                relate(item, peer, "원문 해치 참조")
    areas = []
    for item in items:
        if "area_m2" not in item:
            continue
        shape = Polygon(item["points"])
        names = [n for n in labels if shape.covers(Point(n["label"]["point"]))]
        if names:
            name = " / ".join(dict.fromkeys(n["title"] for n in names))
            label = name + " 후보"
            for n in names:
                relate(n, item, "정렬점 포함 · 직접 지정 미확인")
        else:
            label = "무명 구획"
        kind = {"rim": "해치 경계", "hatch": "해치"}.get(item["category"], "외곽")
        item["title"] = f"{label} · {kind}"
        areas.append((item, shape, names))
    named = [(i, s) for i, s, n in areas if n]
    # Only an unnamed contour between separate labeled portions of the
    # same placement is suggested as a link.
    for item, shape, names in areas:
        if (
            not names
            and len({_title(q) for q, s in named if s.distance(shape) <= 0.25}) > 1
        ):
            item["title"] = item["title"].replace("무명 구획", "연결부 후보")
            item["notes"].append("인접 구획 사이의 무명 형상 · 연결 기능 미확인")
        if item["category"] == "hatch":
            for shell, boundary, _ in areas:
                if shell["category"] == "outline" and boundary.covers(shape):
                    relate(
                        item,
                        shell,
                        "외곽과 내부 해치",
                        boundary.boundary.distance(shape.boundary),
                    )
    for item in items:
        if "area_m2" in item or not areas:
            continue
        line = LineString(item["points"])
        close, shape, _ = min(areas, key=lambda part: line.centroid.distance(part[1]))
        item["title"] = _title(close) + " · " + item["title"]
        relate(item, close, "같은 배치 · 근접 구획", shape.distance(line))
    return bool(named)


def _guide_pairs(guides, open_lines):
    for a, b in combinations(guides, 2):
        u, v = a["points"], b["points"]
        if len(u) != 2 or len(v) != 2:
            continue
        ux, uy = (y - x for x, y in zip(*u, strict=True))
        vx, vy = (y - x for x, y in zip(*v, strict=True))
        product = a["length_m"] * b["length_m"]
        if product <= 0 or abs(ux * vy - uy * vx) > 1e-6 * product:
            continue
        gap = LineString(u).distance(LineString(v))
        if not 0 < gap <= APPROACH_M:
            continue
        matched = False
        for path in open_lines:
            ends = [
                [p for p in pair if path.distance(Point(p)) <= 1e-7] for pair in (u, v)
            ]
            if all(len(e) == 1 for e in ends):
                relate(
                    a,
                    b,
                    "같은 열린 선에 닿는 끝점 사이",
                    math.dist(ends[0][0], ends[1][0]),
                )
                matched = True
                break
        if not matched:
            relate(a, b, "평행한 유한 선분 사이", gap)


class Collector:
    def __init__(self, matrix):
        self.matrix = matrix
        self.items = {}
        self.frames = {}
        self.warnings = set()
        self.budget = 60000
        self.plants = []
        self.guard = []
        self.schedule = []
        self.equipment = site_equipment.empty()
        self.street = site_street.empty()
        self.surfaces = site_surfaces.empty()
        self.routes = route_plan.empty()

    def add(self, item, frame=None):
        if key(item) in self.items:
            return self.items[key(item)]
        self.budget -= (
            len(item["points"]) + len(item.get("hatch", {}).get("strokes", [])) * 2
        )
        if self.budget < 0 or len(self.items) >= 4096:
            raise ValueError("평면 부대시설 대조 한도 초과")
        if frame:
            self.frames[frame["path"]] = frame
        self.items[key(item)] = item
        return item

    def placed(self, entity, matrix, category, title, **kwargs):
        try:
            return occurrence(entity, matrix, category, title, **kwargs)
        except (
            ArithmeticError,
            AttributeError,
            TypeError,
            IndexError,
            ValueError,
        ) as exc:
            reason = (
                str(exc) if isinstance(exc, ValueError) else "지원하지 않는 평면 객체"
            )
            if len(self.warnings) < 128:
                self.warnings.add(f"{entity.dxf.handle} · {reason}")
            return None

    def read(self, role, doc):
        if role in ("primary", "planting"):
            for e in doc.modelspace().query("LINE LWPOLYLINE ARC"):
                if _PLANT_LINE.search(e.dxf.layer):
                    row = self.placed(
                        e,
                        self.matrix,
                        "plant",
                        "식재 선 · 교목 위치와 구분",
                        drawing=role,
                    )
                    if row:
                        self.plants.append(row)
                        if len(self.plants) >= 4096:
                            self.warnings.add("식재 선 대조 한도 초과")
                            return
        if role == "base":
            self.community(doc)
            self.guard = access(self, doc)
        if role == "facility":
            self.schedule = list(schedule(doc, self.warnings))

    def community(self, doc):
        model = doc.modelspace()
        labels = []
        for text in model.query("TEXT MTEXT"):
            name = text.plain_text().strip()
            if _COMMUNITY.search(re.sub(r"\s+", "", name)):
                row = self.placed(text, self.matrix, "label", name[:120])
                if row:
                    labels.append(self.add(row))
        if not labels:
            return
        reachable = set()
        parents = []
        for block in doc.blocks:
            if block.block.is_xref or not block.is_block_layout:
                continue
            kinds = Counter(child.dxftype() for child in block)
            if kinds["HATCH"] and kinds["LWPOLYLINE"]:
                reachable.add(block.name.casefold())
            if kinds["INSERT"]:
                parents.extend(
                    (block.name.casefold(), ref.dxf.name.casefold())
                    for ref in block.query("INSERT")
                )
        for _ in range(16):
            old = len(reachable)
            reachable.update(a for a, b in parents if b in reachable)
            if len(reachable) == old:
                break
        remaining, scans = 4096, 100000
        boundaries = []

        def visit(ref, ancestor=None, parent=None, seen=()):
            nonlocal remaining, scans
            name = ref.dxf.name.casefold()
            if name not in reachable:
                return
            if name in seen or len(seen) >= 16:
                self.warnings.add("순환 또는 깊은 블록 · 하위 형상 보류")
                return
            for block, total, frame in placements(
                doc, ref, remaining, ancestor, parent
            ):
                remaining -= 1
                scans -= len(block)
                if scans < 0:
                    raise ValueError("부대시설 블록 탐색 한도 초과")
                children = []
                matrix = compose(self.matrix, total)
                possible = _possible(block, matrix, labels)
                rejected = set()
                for child in block:
                    kind = child.dxftype()
                    if kind == "INSERT":
                        visit(child, total, frame, seen + (name,))
                        continue
                    if not possible or kind not in PATH_TYPES:
                        continue
                    if kind == "HATCH":
                        category, title = "hatch", "해치"
                    elif _CENTER.search(child.dxf.layer):
                        category, title = "axis", "중심선"
                    else:
                        category, title = "open", "열린 경로"
                    before = self.warnings.copy()
                    row = self.placed(child, matrix, category, title, frame=frame)
                    rejected.update(self.warnings - before)
                    if row:
                        if category == "open" and "area_m2" in row:
                            row["category"] = "outline"
                        children.append(row)
                if not _assign(children, labels):
                    self.warnings.difference_update(rejected)
                    continue
                for row in children:
                    self.add(row, frame)
                    if row["category"] in ("outline", "open"):
                        boundaries.append(row)

        for ref in model.query("INSERT"):
            visit(ref)
        if boundaries:
            self.connections(model, boundaries)

    def connections(self, model, boundaries):
        contours = [(row, LineString(row["points"])) for row in boundaries]
        guides = []
        for e in model.query("LINE LWPOLYLINE ARC"):
            if not _GUIDE.search(e.dxf.layer) or (
                e.dxftype() == "LWPOLYLINE" and e.closed
            ):
                continue
            row = self.placed(e, self.matrix, "approach", "접근선 후보")
            if not row:
                continue
            path = LineString(row["points"])
            links = [
                (path.distance(s), i)
                for i, s in contours
                if path.distance(s) <= APPROACH_M
            ]
            if not links:
                continue
            distance, peer = min(links, key=lambda p: p[0])
            purpose = (
                "인접 패턴선"
                if "hatch" in e.dxf.layer.casefold()
                else "접근선 후보"
                if distance <= NEAR_M
                else "인접 계획선"
            )
            row["title"] = _title(peer) + " · " + purpose
            row["notes"].append("원문 선 사이 거리 · 유효 보행폭이나 출입문 폭 미확인")
            relate(row, peer, "계획선과 경계", distance)
            guides.append(self.add(row))
        if len(guides) <= 256:
            _guide_pairs(
                guides, [line for item, line in contours if item["category"] == "open"]
            )
        else:
            self.warnings.add("접근선이 많아 평행선 대조 보류")
        for outline, _ in contours:
            if "area_m2" not in outline:
                continue
            shell = Polygon(outline["points"])
            for row in self.plants:
                line = LineString(row["points"])
                if shell.intersects(line):
                    relate(
                        self.add(row),
                        outline,
                        "구획 내 식재 선 길이",
                        shell.intersection(line).length,
                    )

    def result(self, greens):
        green_names(self.guard, greens)
        route_context.relate_green(self.surfaces["faces"], greens)
        for item in self.items.values():
            if item["category"] != "outline":
                continue
            line = LineString(item["points"])
            neighbors = {}
            for entry in greens:
                edges = entry["source"]["edges"]
                if (
                    entry["drawing"] != "green"
                    or not edges
                    or any("major" in e for e in edges)
                ):
                    continue
                perimeter = LineString([p for e in edges for p in flatten(e)])
                if line.distance(perimeter) <= NEAR_M + 0.0001:
                    neighbors["green/" + entry["path"]] = edges
            if (
                neighbors
                and sum(map(len, neighbors.values())) * len(item["source"]["edges"])
                <= 100000
            ):
                band = compare_band(item["source"]["edges"], neighbors, NEAR_M)
                if band and band["paths"]:
                    item["band"] = band
                    for target in band["paths"]:
                        item["links"].append(
                            {"target": target, "relation": "녹지 근접 구간"}
                        )
        return {
            "edition": ANNEX_VIEW,
            "items": list(self.items.values()),
            "frames": list(self.frames.values()),
            "warnings": sorted(self.warnings),
            "schedule": self.schedule,
            "equipment": self.equipment,
            "street": site_street.finish(self.street, greens),
            "surfaces": site_surfaces.finish(self.surfaces),
            "routes": route_plan.finish(self.routes),
        }
