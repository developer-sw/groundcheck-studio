"""Occurrence-preserving extraction of play and outdoor exercise linework.

The existing 48-path symbol is an overview. Detail is a separate, bounded
definition catalogue referenced by registered placements, never by name alone.
"""

import base64
import math
import re
from collections import defaultdict

import numpy as np
import shapely as sh
from ezdxf import DXFError
from ezdxf.xclip import XClip
from shapely import Point, Polygon

from .adapters.dxf import MAX_NESTING, Unsupported
from .adapters.dxf_instances import (
    MAX_DEFINITION_ENTITIES,
    MAX_DEFINITIONS,
    MAX_INSTANCES,
)
from .annex_ink import placements
from .equipment_curves import TOLERANCE_M, read_parts
from .site_canopy import local_caption, text_anchors
from .site_clearance import examine
from .source_spatial import project_xy

EDITION = "equipment/2"
MAX_DEFINITION_POINTS = 750_000
MAX_PLACED_POINTS = 1_500_000
MAX_LEAVES = 100_000
KINDS = {"play", "exercise"}


def equipment_kind(text):
    value = re.sub(r"\s+", "", text).casefold()
    if re.search(r"놀이(?:기구|시설|터)|play(?:ground|equipment)", value):
        return "play"
    if re.search(r"운동(?:기구|시설)|fitness|exercise", value):
        return "exercise"
    return None


def empty():
    return {"edition": EDITION, "definitions": [], "units": [], "warnings": []}


def _role(e):
    if e.dxftype() in {"TEXT", "MTEXT"}:
        return "label"
    layer = e.dxf.layer.rsplit("$0$", 1)[-1].casefold()
    if re.search(r"안전(?:거리|구역)|safety|clearance", layer):
        return "safety"
    if "치수" in layer or "dim" in layer:
        return "dimension"
    if re.search(r"중심|(?:^|[-_ ])cen(?:ter|tre)?(?:$|[-_ ])", layer):
        return "axis"
    return "hatch" if e.dxftype() == "HATCH" else "body"


def _require(ok):
    if not ok:
        raise ValueError("DXF_RESOURCE_LIMIT")


def _definition(block, scale, reader, budget):
    group = {}
    held = []
    extras = []
    count = 0
    for e in block:
        if e.dxftype() == "INSERT":
            continue
        budget["leaves"] += 1
        _require(budget["leaves"] <= MAX_DEFINITION_ENTITIES)
        d = e.dxf
        try:
            parts, closed, shape, extra = read_parts(e, TOLERANCE_M / scale, reader)
            n = sum(len(p) for p in parts)
            budget["points"] += n
            budget["points"] += 2 * len(extra.get("strokes", [])) + 3 * len(
                extra.get("faces", [])
            )
            _require(budget["points"] <= MAX_DEFINITION_POINTS)
            xyz = np.asarray([p for path in parts for p in path], dtype="<f8")
            if xyz.shape != (n, 3) or not n or not np.isfinite(xyz).all():
                raise Unsupported("invalid coordinates")
        except (Unsupported, DXFError, ArithmeticError, IndexError) as exc:
            reason = str(exc) if isinstance(exc, Unsupported) else "invalid entity"
            record = {
                "handle": d.handle,
                "kind": e.dxftype(),
                "layer": d.layer,
                "reason": reason,
            }
            if e.dxftype() == "ARC" and reason == "coincident arc angles":
                record.update(radius=d.radius, angles=[d.start_angle, d.end_angle])
            held.append(record)
            continue
        key = (d.layer, e.dxftype(), _role(e), closed, shape)
        if key not in group:
            group[key] = {
                "layer": d.layer,
                "kind": e.dxftype(),
                "role": key[2],
                "closed": closed,
                "handles": [],
                "counts": [],
                "vertices": bytearray(),
            }
            if shape:
                group[key]["spline"] = dict(
                    zip(
                        ("degree", "knots", "controls", "weights", "fit", "periodic"),
                        shape,
                        strict=True,
                    )
                )
        batch = group[key]
        batch["vertices"].extend(xyz.tobytes())
        batch["handles"].append(d.handle)
        batch["counts"].append(n)
        if extra:
            if len(parts) > 1:
                extra["parts"] = [len(p) for p in parts]
            extras.append({"handle": d.handle, **extra})
        count += n + 2 * len(extra.get("strokes", [])) + 3 * len(extra.get("faces", []))
    for batch in group.values():
        batch["vertices"] = base64.b64encode(batch["vertices"]).decode("ascii")
    return {
        "id": block.block_record_handle,
        "name": block.name,
        "batches": list(group.values()),
        "records": extras,
        "held": held,
        "points": count,
    }


def _register(m, tf):
    # Row-major source XYZ -> calibrated XYZ. Keep the translated Z separately
    # from physical heights and from any renderer's ground offset.
    a, b, x, c, d, y = m[:6]
    placement = np.asarray(list(tf)).reshape(4, 4).T
    return (
        np.array([[a, b, 0, x], [c, d, 0, y], [0, 0, math.hypot(a, c), 0]]) @ placement
    )


def instances(plan):
    """Decode once per definition. Never weld coincident paths or array cells."""
    blocks = {d["id"]: d for d in plan["definitions"]}
    cached = {}
    for unit in plan["units"]:
        for frame in unit["frames"]:
            block = blocks[frame["chain"][-1]["definition_id"]]
            m = np.asarray(frame["transform"]).reshape(3, 4)
            for batch in block["batches"]:
                if id(batch) not in cached:
                    b = base64.b64decode(batch["vertices"], validate=True)
                    arr = np.frombuffer(b, dtype="<f8").reshape(-1, 3)
                    if len(arr) != sum(batch["counts"]) or len(batch["handles"]) != len(
                        batch["counts"]
                    ):
                        raise ValueError("INVALID_EQUIPMENT_DATA")
                    cached[id(batch)] = arr
                xyz = cached[id(batch)] @ m[:, :3].T + m[:, 3]
                if not np.isfinite(xyz).all():
                    raise ValueError("INVALID_EQUIPMENT_DATA")
                yield unit, frame, batch, xyz


def _labels(doc, m, zones):
    anchors = text_anchors(list(doc.modelspace().query("TEXT")))
    labels = defaultdict(list)
    _require(
        len(anchors) * sum(1 for _ in doc.modelspace().query("LEADER")) <= 2_000_000
    )
    for lead in doc.modelspace().query("LEADER"):
        if len(lead.vertices) < 2:
            continue
        text = local_caption(lead.vertices[-1], anchors)
        if not text or not (kind := equipment_kind(text.dxf.text)):
            continue
        tip = project_xy(m, list(lead.vertices[0])[:2])
        # Outside the boundary is only a proximity hint, even when the
        # displacement is a small fraction of the lettering height.
        candidates = []
        for path, z in zones.items():
            distance = z.distance(Point(tip))
            if distance <= text.dxf.height * math.hypot(m[0], m[3]) * 0.1:
                candidates.append((path, distance))
        if len(candidates) == 1:
            path, gap = candidates[0]
            labels[path].append(
                {
                    "leader": lead.dxf.handle,
                    "handle": text.dxf.handle,
                    "label": text.dxf.text.strip(),
                    "tip": tip,
                    "kind": kind,
                    "gap_m": gap,
                }
            )
    return labels


def _clearance(lines):
    """Node the review copy at source precision. No shell or compliance inferred."""
    geom = sh.multilinestrings(lines)
    if len(lines) > 1000 or sh.get_num_coordinates(geom) > 30000:
        return {"raw_m": geom.length, "state": "limit"}
    # GEOS alone will not split a collinear overshoot at a vertex a few
    # nanometres off the segment. Keep the unmodified coordinates in batches.
    noded = sh.union_all(lines, grid_size=1.0e-8)
    paths = [sh.get_coordinates(p).tolist() for p in sh.get_parts(sh.line_merge(noded))]
    _require(sum(map(len, paths)) <= 100000)
    return {
        "raw_m": geom.length,
        "state": "review",
        "unique_m": noded.length,
        "paths": paths,
    }


def _annotate(plan, items, details, facility, m, base):
    zones = {
        a["path"]: Polygon(a["polygons"][0][0], a["polygons"][0][1:])
        for a in details
        if a["kind"] == "detail" and not a["repaired"] and len(a["polygons"]) == 1
    }
    labels = _labels(facility, m, zones)
    bounds = {}
    safety = defaultdict(list)
    analyses = defaultdict(list)
    outlines = defaultdict(list)
    parts = {
        d["id"]: {r["handle"]: r["parts"] for r in d["records"] if "parts" in r}
        for d in plan["definitions"]
    }
    for unit, frame, batch, xyz in instances(plan):
        if batch["role"] == "label":
            continue
        key = unit["path"]
        lo, hi = xyz.min(axis=0), xyz.max(axis=0)
        if key in bounds:
            a, b = bounds[key]
            lo, hi = np.minimum(lo, a), np.maximum(hi, b)
        bounds[key] = lo, hi
        loops = parts[frame["chain"][-1]["definition_id"]]
        counts = batch["counts"]
        if batch["kind"] == "HATCH":
            counts = [
                count
                for h, n in zip(batch["handles"], counts, strict=True)
                for count in loops.get(h, [n])
            ]
        group = sh.linestrings(
            xyz[:, :2], indices=np.repeat(np.arange(len(counts)), counts)
        )
        outlines[key].append(group)
        unit["stroke_count"] = unit.get("stroke_count", 0) + len(batch["handles"])
        if batch["role"] == "safety":
            safety[key].extend(group)
            analyses[key].extend((base.entitydb[h], frame) for h in batch["handles"])
    for unit in plan["units"]:
        key = unit["path"]
        item = items[key]
        if key not in bounds:
            unit["warnings"].append("표시 가능한 선 없음 · 원문 검토 필요")
            continue
        lo, hi = bounds[key]
        xy = ((lo[:2] + hi[:2]) / 2).tolist()
        unit["bounds"] = [*lo[:2].tolist(), *hi[:2].tolist()]
        unit["z_range_m"] = [float(lo[2]), float(hi[2])]
        if not item["lines"]:
            item.update(width_m=float(hi[0] - lo[0]), depth_m=float(hi[1] - lo[1]))
        local = [k for k, z in zones.items() if z.covers(Point(xy))]
        item.update(xy=xy, inside_detail=bool(local))
        if len(local) == 1:
            path = local[0]
            unit["zone"] = path
            zone = zones[path]
            sh.prepare(zone)
            ink = np.concatenate(outlines[key])
            if sh.contains_properly(zone, ink).all():
                unit["zone_relation"] = "inside"
            elif sh.covers(zone, ink).all():
                unit["zone_relation"] = "contact"
            elif sh.disjoint(zone, ink).all():
                unit["zone_relation"] = "outside"
            else:
                unit["zone_relation"] = "crossing"
            if len(labels[path]) == 1 and labels[path][0]["kind"] == item["kind"]:
                hint = labels[path][0]
                unit["caption"] = hint
                if hint["gap_m"] > 0:
                    unit["warnings"].append(
                        "인출점이 구역 밖에 있습니다. 가까운 표기 후보입니다."
                    )
            else:
                unit["warnings"].append("구역 명칭 대응 보류")
        else:
            unit["warnings"].append("구역 경계가 없거나 겹칩니다.")
        if key in safety:
            unit["safety"] = _clearance(safety[key])
            ends = examine(analyses[key])
            if ends is not None:
                unit["safety"]["ends"] = ends
        primary = unit["frames"][0]["names"][0].rsplit("$0$", 1)[-1]
        if item["kind"] == "play":
            item["label"] = f"놀이기구 · {primary}"
        else:
            names = {n["text"] for n in unit["labels"]}
            if names and names != {primary}:
                unit["warnings"].append(
                    "블록 이름과 내부 문자가 다릅니다. 기구명 확인 필요"
                )
            item["label"] = f"운동기구 · {primary}"


def read_equipment(base, facility, m, items, details, reader):
    plan = empty()
    if not items:
        return plan
    blocks = {}
    scale = defaultdict(float)
    units = {}
    depth = 0

    def walk(ref, tf=None, parent=None, seen=()):
        nonlocal depth
        if XClip(ref).has_clipping_path or not ref.block() or ref.block().block.is_xref:
            if parent:
                units[parent["path"].split("/")[0]]["warnings"].append(
                    f"{ref.dxf.handle} 참조·클립 미해석"
                )
            return
        for block, total, frame in placements(
            base, ref, MAX_INSTANCES - depth, tf, parent
        ):
            path = frame["path"]
            if not parent and path not in items:
                continue
            depth += 1
            definition = block.block_record_handle
            _require(definition not in seen and len(seen) < MAX_NESTING)
            matrix = _register(m, total)
            gain = float(np.linalg.norm(matrix[:, :3], ord=2))
            _require(math.isfinite(gain) and gain > 0)
            frame["transform"] = matrix.flatten().tolist()
            if not parent:
                units[path] = {
                    "path": path,
                    "kind": items[path]["kind"],
                    "height_m": None,
                    "frames": [],
                    "labels": [],
                    "leaves": 0,
                    "warnings": [],
                }
            units[path.split("/")[0]]["frames"].append(frame)
            blocks[definition] = block
            _require(len(blocks) <= MAX_DEFINITIONS)
            scale[definition] = max(scale[definition], gain)
            for child in block:
                if child.dxftype() == "INSERT":
                    walk(child, total, frame, (*seen, definition))

    for ref in base.modelspace().query("INSERT"):
        if (
            ref.dxf.handle in items
            or ref.mcount > 1
            and any(k.startswith(ref.dxf.handle + "[") for k in items)
        ):
            walk(ref)
    budget = defaultdict(int)
    catalog = {
        key: _definition(b, scale[key], reader, budget) for key, b in blocks.items()
    }
    plan["definitions"] = list(catalog.values())
    leaves = points = 0
    for unit in units.values():
        for frame in unit["frames"]:
            block = catalog[frame["chain"][-1]["definition_id"]]
            unit["leaves"] += len(block["held"]) + sum(
                len(b["handles"]) for b in block["batches"]
            )
            points += block["points"]
            _require(points <= MAX_PLACED_POINTS)
            for record in block["records"]:
                if record.get("text"):
                    unit["labels"].append(
                        {
                            "path": frame["path"] + "/" + record["handle"],
                            "text": record["text"],
                        }
                    )
            if block["held"]:
                unit["warnings"].append(
                    f"{frame['path']} · 원문 {len(block['held'])}건 표시 보류"
                )
        leaves += unit["leaves"]
        _require(leaves <= MAX_LEAVES)
        plan["units"].append(unit)
    _annotate(plan, items, details, facility, m, base)
    for missing in items.keys() - units.keys():
        plan["warnings"].append(f"{missing} 참조·클립 미해석")
    return plan


def _checked_count(block):
    records = {r["handle"]: r for r in block["records"]}
    keys = {h["handle"] for h in block["held"]}
    if len(records) != len(block["records"]) or len(keys) != len(block["held"]):
        return None
    points = 0
    for b in block["batches"]:
        raw = base64.b64decode(b["vertices"], validate=True)
        size = sum(b["counts"])
        if (
            len(raw) != 24 * size
            or not np.isfinite(np.frombuffer(raw, dtype="<f8")).all()
        ):
            return None
        points += size
        for h, n in zip(b["handles"], b["counts"], strict=True):
            if h in keys or n < 1:
                return None
            keys.add(h)
            r = records.pop(h, {})
            if "parts" in r and sum(r["parts"]) != n:
                return None
            if b["kind"] == "HATCH":
                if not (r.get("hatch_note") or r.get("strokes") or r.get("faces")):
                    return None
                if any(i < 0 or i >= n for tri in r.get("faces", []) for i in tri):
                    return None
            if (b["role"] == "label" and "text" not in r) or (
                b["kind"] == "POLYLINE" and "vertex_handles" not in r
            ):
                return None
            points += 2 * len(r.get("strokes", [])) + 3 * len(r.get("faces", []))
    if records or block["points"] != points:
        return None
    return len(keys)


def complete(layers):
    """Before caching or publishing, require a resolvable definition per frame."""
    plan = (layers.get("annex") or {}).get("equipment")
    if not isinstance(plan, dict) or plan.get("edition") != EDITION:
        return False
    try:
        items = {x["path"]: x["kind"] for x in layers["fixtures"] if x["kind"] in KINDS}
        catalogue = {}
        visits = set()
        for d in plan["definitions"]:
            if d["id"] in catalogue:
                return False
            count = _checked_count(d)
            if count is None:
                return False
            catalogue[d["id"]] = count
        for unit in plan["units"]:
            key = unit["path"]
            if unit["height_m"] is not None or (
                "bounds" in unit and items.pop(key, None) != unit["kind"]
            ):
                return False
            total = 0
            for frame in unit["frames"]:
                parent = frame["path"]
                if parent in visits or parent.split("/")[0] != key:
                    return False
                if "/" in parent and parent.rpartition("/")[0] not in visits:
                    return False
                if len(frame["transform"]) != 12 or len(frame["chain"]) != len(
                    frame["names"]
                ):
                    return False
                required = "/".join(
                    step["handle"]
                    + (
                        f"[{step['cell'][0]},{step['cell'][1]}]"
                        if step.get("cell")
                        else ""
                    )
                    for step in frame["chain"]
                )
                if parent != required:
                    return False
                visits.add(parent)
                total += catalogue[frame["chain"][-1]["definition_id"]]
            if key not in visits or total != unit["leaves"]:
                return False
        return not items
    except (ValueError, IndexError, KeyError, TypeError):
        return False
