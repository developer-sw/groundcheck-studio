"""Addressable roadway, pedestrian and pattern evidence in the existing site frame."""

import math
import re

from . import route_context, route_ink
from .adapters.dxf import Unsupported
from .annex_ink import compose, placements
from .site_editions import evidence_digest
from .street_ink import CHORD, _require

EDITION = "routes/1"
_GUIDE = re.compile(
    r"도로|보도|보행|지상주차|지하주차|통행|차도|출입|램프|경사로|계단|진출|진입|^(?:dn|up)$|road|walk|driveway|ramp|parking",
    re.IGNORECASE,
)
_LEAF = {"LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE", "ELLIPSE", "SPLINE"}
_STREET = re.compile(r"도로|차도|road|driveway", re.IGNORECASE)
_SCOPE = re.compile(r"구역계|대지경계|boundary|site.limit", re.IGNORECASE)
_HINT = re.compile(
    r"계획|보도|보행|동선|포장|통행|경계석|진입|경사로|walk|path|pav(?:e|ing)|ramp|curb|kerb",
    re.IGNORECASE,
)
_LABELS = {
    "border": "구역계 원선",
    "road": "도로 원선",
    "paving": "포장 구획선",
    "plan": "보행·차량 동선 검토선",
    "marking": "계획 무늬선",
    "plot": "구획 참조",
    "grid": "계획 해치 경계",
    "placed": "계획 반복선",
}


def empty():
    return {
        "edition": EDITION,
        "sagitta_m": CHORD,
        "paths": [],
        "held": [],
        "closures": [],
        "aliases": [],
    }


def _role(layer):
    if _SCOPE.search(layer):
        return "border"
    if _STREET.search(layer):
        return "road"
    if "근린생활" in layer:
        return "plot"
    if re.search("pave|포장", layer, re.IGNORECASE):
        return "paving"
    if "hatch" in layer.lower():
        return "marking"
    return "plan"


def _leaves(base, annex, existing, symbols):
    count = 0
    frames = 0

    def descend(ref, seen=(), outer=None, frame=None):
        nonlocal count, frames
        if len(seen) >= 12 or ref.dxf.name.casefold() in seen:
            annex.warnings.add(f"{ref.dxf.handle} · 계획선 반복 참조 보류")
            return
        for block, tf, place in placements(base, ref, 12000 - frames, outer, frame):
            frames += 1
            _require(frames <= 12000)
            if place["path"] in symbols:
                continue
            m = compose(annex.matrix, tf)
            for e in block:
                count += 1
                _require(count <= 50000)
                if e.dxftype() == "INSERT":
                    yield from descend(e, (*seen, ref.dxf.name.casefold()), tf, place)
                elif e.dxftype() in _LEAF:
                    yield e, place["path"] + "/" + e.dxf.handle, m, "placed", place

    for e in base.modelspace():
        h, layer = e.dxf.handle, e.dxf.layer
        t = e.dxftype()
        if t in ("TEXT", "MTEXT"):
            text = e.plain_text().strip()
            if (
                _GUIDE.search(re.sub(r"\s+", "", text))
                and "base/" + h not in annex.items
            ):
                row = annex.placed(e, annex.matrix, "label", text[:120])
                if row:
                    annex.add(row)
            continue
        if t == "INSERT":
            if (
                _HINT.search(layer)
                and h not in symbols
                and "base/" + h not in annex.items
            ):
                yield from descend(e)
            continue
        role = _role(layer)
        if t == "HATCH" and role == "plan" and _HINT.search(layer):
            yield e, h, annex.matrix, "grid", None
        elif t in _LEAF and (
            h in existing or role in ("border", "plot", "road") or _HINT.search(layer)
        ):
            yield e, h, annex.matrix, role, None


def read(annex, base, lines, fixtures, version):
    plan = empty()
    existing = {q["path"] for q in lines}
    symbols = {q["path"] for q in fixtures}
    budget = 0
    for ent, path, m, role, frame in _leaves(base, annex, existing, symbols):
        _require(len(plan["paths"]) + len(plan["held"]) < 8000)
        if "base/" + path in annex.items:
            plan["aliases"].append(path)
            continue
        try:
            item = route_ink.read(ent, m, path, role, _LABELS[role], version)
        except (ValueError, ArithmeticError, Unsupported) as exc:
            if str(exc) == "DXF_RESOURCE_LIMIT":
                raise
            plan["held"].append({"path": path, "reason": str(exc) or "원선 추가 검토"})
            continue
        if frame:
            annex.frames[frame["path"]] = frame
            item["frame"] = frame["path"]
        budget += len(item["source"]["edges"]) + sum(
            len(r["points"]) for r in item["runs"]
        )
        _require(budget <= 200000)
        plan["paths"].append(item)
    route_ink.partition(plan["paths"], annex)
    plan["closures"] = list(route_ink.proposals(plan["paths"]))
    route_context.connect(plan, annex, _GUIDE)
    return plan


def finish(plan):
    return {**plan, "content_sha256": evidence_digest(plan)}


def complete(layers):
    annex = layers.get("annex") or {}
    plan = annex.get("routes")
    if not isinstance(plan, dict) or plan.get("edition") != EDITION:
        return False
    try:
        if (
            plan["sagitta_m"] != CHORD
            or evidence_digest(plan) != plan["content_sha256"]
        ):
            return False
        catalog = {r["path"]: r for r in plan["paths"]}
        if len(catalog) != len(plan["paths"]):
            return False
        source = {r["path"] for r in annex["items"] if r["drawing"] == "base"}
        frames = {f["path"] for f in annex["frames"]}
        aliases = set(plan["aliases"])
        if not aliases <= source or set(catalog) & source:
            return False
        supported = set(catalog) | aliases | {h["path"] for h in plan["held"]}
        if any(r["path"] not in supported for r in layers.get("lines", [])):
            return False
        for p in catalog.values():
            if not p["runs"] or p["source"]["handle"] != p["path"].rsplit("/", 1)[-1]:
                return False
            if "frame" in p and p["frame"] not in frames:
                return False
            for run in p["runs"]:
                if (
                    not 0 <= run["t0"] < run["t1"] <= 1
                    or run["edge"] >= max(1, len(p["source"]["edges"]))
                    or len(run["points"]) < 2
                ):
                    return False
        for c in plan["closures"]:
            road = catalog[c["road"]]
            ref = c["boundary"]
            other = catalog[ref["handle"]]
            if (
                c["status"] != "comparison"
                or road["role"] != "road"
                or road["source"]["closed"]
                or other["role"] != "border"
                or ref["edge"] >= len(other["source"]["edges"])
                or not math.isclose(
                    c["area_m2"],
                    c["display_m2"],
                    abs_tol=(road["length_m"] + c["closing_length_m"]) * CHORD,
                )
            ):
                return False
        return True
    except (KeyError, ValueError, IndexError, TypeError):
        return False
