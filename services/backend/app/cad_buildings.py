"""Link reviewed CAD faces to model-space annotations before applying any map scale."""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from unicodedata import normalize

from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon

from .adapters.dxf_area_review import MAX_PAIRS


@dataclass
class OutlineReview:
    numbers: set[str] = field(default_factory=set)
    floors: set[int] = field(default_factory=set)
    number_ids: list[str] = field(default_factory=list)
    floor_ids: list[str] = field(default_factory=list)
    warnings: set[str] = field(default_factory=set)

    def details(self):
        # Keep every occurrence for source navigation even if the values agree.
        return {
            "numbers": sorted(self.numbers),
            "floors": sorted(self.floors),
            "number_evidence_ids": self.number_ids,
            "floor_evidence_ids": self.floor_ids,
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


def review(items, outline_keys, invalid, evidence_id, *, entries=()):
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
    faces, owners = [], []
    for item in items:
        key = item["key"]
        if key not in reviews:
            continue
        geometry = item["geometry"] or {}
        if geometry.get("type") == "polyline":
            reviews[key].warnings.add("BUILDING_OPEN_OUTLINE")
        elif key in invalid or geometry.get("type") != "polygon":
            reviews[key].warnings.add("BUILDING_INVALID_OUTLINE")
        else:
            exterior, *holes = geometry["rings"]
            faces.append(Polygon(exterior, holes))
            owners.append(reviews[key])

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
    return reviews
