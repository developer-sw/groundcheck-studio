"""Flag native model boundaries that require a common coverage decision."""

from shapely import STRtree
from shapely.geometry import Polygon

MAX_PAIRS = 40_000
MAX_RELATED = 16


def compare_boundaries(items, warnings):
    faces = [
        item
        for item in items
        if item["attributes"]["space"] == "model"
        and item["geometry"]
        and item["geometry"]["type"] == "polygon"
    ]
    if len(faces) < 2:
        return
    shapes = []
    for item in faces:
        exterior, *holes = item["geometry"]["rings"]
        shapes.append(Polygon(exterior, holes))
    tree = STRtree(shapes)
    examined = 0
    for i, shape in enumerate(shapes):
        for j in tree.query(shape):
            if j <= i:
                continue
            examined += 1
            if examined > MAX_PAIRS:
                warnings.append(
                    "area overlap comparison limit; review remaining coverage"
                )
                for source in faces:
                    source["attributes"]["area_review_incomplete"] = True
                return
            other = shapes[j]
            # A shared fence line or a point of contact does not duplicate area.
            if not shape.relate_pattern(other, "T********"):
                continue
            field = "duplicate_keys" if shape.equals(other) else "overlap_keys"
            for source, neighbor in ((faces[i], faces[j]), (faces[j], faces[i])):
                review = source["attributes"].setdefault(
                    "cad_area_review",
                    {"state": "needs_review", "duplicate_keys": [], "overlap_keys": []},
                )
                if len(review[field]) < MAX_RELATED:
                    review[field].append(neighbor["key"])
                else:
                    review["truncated"] = True
    unresolved = sum("cad_area_review" in item["attributes"] for item in faces)
    if unresolved:
        warnings.append(
            f"{unresolved} area boundaries have duplicate or overlapping coverage; review before aggregation"
        )
