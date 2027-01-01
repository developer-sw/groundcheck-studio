"""Link reviewed CAD faces to model-space annotations before applying any map scale."""

import math
import re
import struct
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import pairwise
from unicodedata import normalize

from shapely import STRtree, constrained_delaunay_triangles, remove_repeated_points
from shapely.errors import GEOSException
from shapely.geometry import LineString, Point, Polygon

from .adapters.dxf_area_review import MAX_PAIRS
from .cad_review import CLOSE_GAP, CLOSURE_RULES, HOLD_GAP
from .source_spatial import project_xy

# A drafting tolerance for a proposed endpoint merge, not a survey precision.
# Bound the displacement by 0.1 mm and by 1% of either incident edge.
MAX_GAP_M = 0.0001


def duplicate_count(points):
    return sum(a == b for a, b in pairwise(points))


def valid_caps(face):
    """Check the constrained cap about the same local origin and float precision as GLB."""
    x, y = face.exterior.coords[0]

    def local(p):
        return struct.unpack("<ff", struct.pack("<ff", p[0] - x, p[1] - y))

    try:
        clean = remove_repeated_points(face)
        caps = constrained_delaunay_triangles(clean)
        areas = []
        for triangle in caps.geoms:
            (ax, ay), (bx, by), (cx, cy) = map(local, triangle.exterior.coords[:3])
            det = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
            if not math.isfinite(det) or not det or triangle.area <= 0:
                return False
            areas.append(triangle.area)
        return bool(areas) and math.isclose(math.fsum(areas), face.area, rel_tol=1e-8)
    except (GEOSException, OverflowError):
        return False


def endpoint_review(item, points, matrix, *, requested, invalid):
    """Retain every source vertex. The derived ring replaces only the last point."""
    start, end = points[0], points[-1]
    gap = math.dist(start, end)
    info = {
        "state": "blocked",
        "method": "merge_to_start",
        "start": start,
        "end": end,
        "before": points,
        "ring": None,
        "gap_native": gap,
        "gap_m": None,
        "tolerance_m": MAX_GAP_M,
        "duplicate_count": duplicate_count(points),
        "reason": None,
    }

    def block(code):
        info["reason"] = "BUILDING_CLOSURE_" + code
        return info

    if matrix is None:
        return block("SCALE")
    # The approved transform is a similarity. Work with differences rather
    # than subtracting two translated positions at a potentially huge origin.
    scale = math.hypot(matrix[0], matrix[3])
    if not math.isfinite(scale) or scale <= 0:
        return block("SCALE")
    info["gap_m"] = gap * scale
    attrs = item["attributes"]
    if attrs["entity_type"] not in ("LWPOLYLINE", "POLYLINE") or attrs.get(
        "curve_tolerance_source_units"
    ):
        return block("UNSUPPORTED")
    if invalid or not LineString(points).is_simple:
        return block("INVALID")
    if len(points) < 4:
        return block("DEGENERATE")
    if info["duplicate_count"]:
        return block("DUPLICATE")
    edge_m = min(math.dist(start, points[1]), math.dist(end, points[-2])) * scale
    info["tolerance_m"] = min(MAX_GAP_M, 0.01 * edge_m)
    precision = max(math.ulp(v) for p in (start, end) for v in p) * scale
    info["resolution_m"] = precision
    if precision >= info["tolerance_m"]:
        return block("PRECISION")
    if info["gap_m"] > info["tolerance_m"]:
        return block("GAP")
    ring = [*points[:-1], start.copy()]
    if len({tuple(p) for p in ring[:-1]}) != len(ring) - 1:
        return block("DUPLICATE")
    face = Polygon(ring)
    projected = Polygon([project_xy(matrix, p) for p in ring])
    if not face.is_valid or not projected.is_valid:
        return block("INVALID")
    if (
        not math.isfinite(projected.area)
        or projected.area <= info["tolerance_m"] ** 2
        or not valid_caps(projected)
    ):
        return block("DEGENERATE")
    info.update(state="requested" if requested else "available", ring=ring)
    return info


@dataclass
class OutlineReview:
    numbers: set[str] = field(default_factory=set)
    floors: set[int] = field(default_factory=set)
    number_ids: list[str] = field(default_factory=list)
    floor_ids: list[str] = field(default_factory=list)
    warnings: set[str] = field(default_factory=set)
    duplicates: int = 0
    closure: dict | None = None
    zone_proposal: dict | None = None
    zone_decision: dict | None = None
    height_zones: dict | None = None

    def details(self):
        # Keep every occurrence for source navigation even if the values agree.
        return {
            "numbers": sorted(self.numbers),
            "floors": sorted(self.floors),
            "number_evidence_ids": self.number_ids,
            "floor_evidence_ids": self.floor_ids,
            **({"duplicate_count": self.duplicates} if self.duplicates else {}),
            **({"closure": self.closure} if self.closure else {}),
            **({"zone_proposal": self.zone_proposal} if self.zone_proposal else {}),
            **({"zone_decision": self.zone_decision} if self.zone_decision else {}),
        }

    def floor_property(self):
        (count,) = self.floors
        return {
            "key": "floor_count",
            "value": count,
            "unit": "count",
            "state": "known",
            "evidence_ids": self.floor_ids,
        }


def review_zones(parsed, reviews, matrix, evidence_id, sid, cid, decisions):
    """Only a fresh decision about this source, footprint and proof can lift a conflict."""
    from .cad_height_lines import proposals
    from .store import Problem, checked

    for key, proposal in proposals(parsed, reviews, matrix, evidence_id, sid, cid).items():
        reviews[key].zone_proposal = checked("HeightZoneProposal", proposal)
    for decision in decisions:
        result = reviews.get(decision["handle"])
        if not result:
            raise Problem(422, "INVALID_MAPPING", "Choose a mapped building in this source.")
        result.zone_decision = decision
        if not result.zone_proposal or result.zone_proposal["basis_hash"] != decision["basis_hash"]:
            result.warnings.add("BUILDING_ZONE_STALE")
            continue
        if decision["state"] == "held":
            result.warnings.add("BUILDING_ZONE_HELD")
            continue
        if result.zone_proposal.get("projections") and decision.get("confirm_projection") is not True:
            result.warnings.add("BUILDING_PROJECTION_CONFIRMATION_REQUIRED")
            continue
        from .zone_decisions import adopt

        result.height_zones = adopt(result.zone_proposal, decision)
        if result.height_zones:
            result.warnings.discard("BUILDING_FLOOR_CONFLICT")


def _labels(quote, *, use_numbers=True, use_floors=True):
    """Recognize complete labels only, never infer floors from measurements or block names."""
    numbers, floors = set(), set()
    ambiguous = False
    for line in normalize("NFKC", quote).splitlines():
        text = line.strip()
        if match := re.fullmatch(r"([0-9]{1,9})\s*(?:[Ff]|층)", text):
            if not use_floors:
                continue
            count = int(match[1])
            if count:
                floors.add(count)
            else:
                ambiguous = True
        elif match := re.fullmatch(r"([0-9]{1,9})\s*동?", text):
            if use_numbers:
                numbers.add(match[1])
        elif (use_floors and re.search(r"[0-9]\s*(?:[Ff]|층)", text)) or (
            use_numbers and re.search(r"[0-9]\s*동", text)
        ):
            # Ranges, split levels and qualified labels need a human decision.
            ambiguous = True
    return numbers, floors, ambiguous


def review(items, outline_keys, invalid, evidence_id, *, entries=(), matrix=None):
    """Inspect only model faces explicitly mapped to buildings in this drawing edition."""
    reviews = {key: OutlineReview() for key in outline_keys}
    if not reviews:
        return reviews
    # Explicit layer choices apply independently. Without one, all model
    # annotations of that role still participate, including conflicting values.
    number_layers = {
        e["source_path"] for e in entries if e["target_field"] == "building_number"
    }
    floor_layers = {
        e["source_path"] for e in entries if e["target_field"] == "building_floor"
    }
    decisions = {
        (e["source_path"], e["cad_selector"]["handle"]): e["target_field"]
        for e in entries
        if e["target_field"] in CLOSURE_RULES
    }
    faces, owners = [], []
    for item in items:
        key = item["key"]
        if key not in reviews:
            continue
        result = reviews[key]
        decision = decisions.get((item["layer"], key))
        geometry = item["geometry"] or item["attributes"].get(
            "unaccepted_source_geometry", {}
        )
        if geometry.get("type") == "polyline":
            closure = result.closure = endpoint_review(
                item,
                geometry["coordinates"],
                matrix,
                requested=decision == CLOSE_GAP,
                invalid=key in invalid or not item["geometry"],
            )
            closure["decision"] = decision
            if closure["state"] != "requested":
                result.warnings.add("BUILDING_OPEN_OUTLINE")
            if closure["state"] == "blocked":
                result.warnings.add(closure["reason"])
                continue
            # Associate labels with the possible face before a reviewer opts
            # in, but an available option alone never produces a SceneEntity.
            geometry = {"type": "polygon", "rings": [closure["ring"]]}
        elif decision:
            result.warnings.add("BUILDING_CLOSURE_NOT_OPEN")
            continue
        elif (
            key in invalid or not item["geometry"] or geometry.get("type") != "polygon"
        ):
            result.warnings.add("BUILDING_INVALID_OUTLINE")
            continue
        exterior, *holes = geometry["rings"]
        result.duplicates = sum(duplicate_count(ring) for ring in geometry["rings"])
        if matrix is not None and not result.closure:
            shell, *cutouts = [
                [project_xy(matrix, p) for p in ring] for ring in geometry["rings"]
            ]
            projected = Polygon(shell, cutouts)
            if not projected.is_valid or not valid_caps(projected):
                result.warnings.add("BUILDING_INVALID_OUTLINE")
                continue
        faces.append(Polygon(exterior, holes))
        owners.append(result)

    # Only the reviewer's building outlines compete for labels. A larger site
    # boundary, landscape hatch or unselected layer must not block every building.
    tree = STRtree(faces)
    examined = 0
    for i, face in enumerate(faces):
        hits = tree.query(face)
        examined += len(hits)
        if examined > MAX_PAIRS:
            break
        for j in hits:
            if j > i and face.relate_pattern(faces[j], "T********"):
                owners[i].warnings.add("BUILDING_AMBIGUOUS_OUTLINE")
                owners[j].warnings.add("BUILDING_AMBIGUOUS_OUTLINE")

    for item in items:
        if examined > MAX_PAIRS:
            break
        attrs = item["attributes"]
        if (
            attrs.get("space") != "model"
            or attrs.get("entity_type") not in ("TEXT", "MTEXT")
            or "source_anchor" not in attrs
            or not item["quote"]
        ):
            continue
        numbers, floors, ambiguous = _labels(
            item["quote"],
            use_numbers=not number_layers or item["layer"] in number_layers,
            use_floors=not floor_layers or item["layer"] in floor_layers,
        )
        if not (numbers or floors or ambiguous):
            continue
        # ALIGNED/FIT text belongs to one face only when its whole baseline
        # lies strictly inside that face. Respect holes and avoid bbox matches.
        baseline = attrs.get("source_baseline")
        mark = LineString(baseline) if baseline else Point(attrs["source_anchor"])
        hits = tree.query(mark, predicate="intersects")
        examined += len(hits)
        if examined > MAX_PAIRS or not len(hits):
            continue
        anchor = evidence_id(item["key"])
        for i in hits:
            result = owners[i]
            if (
                ambiguous
                or attrs.get("warnings")
                or len(hits) > 1
                or not faces[i].contains_properly(mark)
            ):
                result.warnings.add("BUILDING_AMBIGUOUS_TEXT")
            if numbers:
                result.numbers.update(numbers)
                result.number_ids.append(anchor)
            if floors:
                result.floors.update(floors)
                result.floor_ids.append(anchor)

    by_number = defaultdict(list)
    for result in owners:
        if examined > MAX_PAIRS:
            result.warnings.add("BUILDING_REVIEW_LIMIT")
            continue
        if not result.numbers:
            result.warnings.add("BUILDING_NUMBER_MISSING")
        elif len(result.numbers) > 1:
            result.warnings.add("BUILDING_NUMBER_CONFLICT")
        else:
            by_number[next(iter(result.numbers))].append(result)
        if not result.floors:
            result.warnings.add("BUILDING_FLOOR_MISSING")
        elif len(result.floors) > 1:
            result.warnings.add("BUILDING_FLOOR_CONFLICT")
    for group in by_number.values():
        if len(group) > 1:
            for result in group:
                result.warnings.add("BUILDING_DUPLICATE_NUMBER")
    for result in reviews.values():
        conflicts = result.warnings - {"BUILDING_OPEN_OUTLINE"}
        if result.closure and conflicts:
            result.closure.update(state="blocked", reason=min(conflicts))
        if result.closure and result.closure["decision"] == HOLD_GAP:
            result.closure["state"] = "held"
            result.warnings.add("BUILDING_CLOSURE_HELD")
    return reviews
