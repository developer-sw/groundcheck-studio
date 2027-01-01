"""Join registered base ink to model-space leaders and paper evidence.

Like the equipment annex this is a read-only overlay. Drawings being
compared are authenticated by the parent binding, not by basename.
"""

import hashlib
import json
import math
from collections import defaultdict

from . import site_canopy, street_book, street_faces, street_ink, street_match
from .source_spatial import project_xy

EDITION = "street/1"


def empty():
    return {
        "edition": EDITION,
        "features": [],
        "sources": [],
        "books": [],
        "warnings": [],
    }


def _leaders(facility, matrix):
    anchors = site_canopy.text_anchors(facility.modelspace().query("TEXT"))
    budget = 0
    for leader in facility.modelspace().query("LEADER"):
        if len(leader.vertices) < 2:
            continue
        budget += 1 + len(anchors)
        street_ink._require(budget <= 2000000)
        text = site_canopy.local_caption(leader.vertices[-1], anchors)
        if text is None:
            continue
        start = leader.vertices[0]
        tip = project_xy(matrix, [start[0], start[1]])
        yield site_canopy.annotation(leader.dxf.handle, leader, text, anchors, tip)


def _features(sources, edges, candidates, warnings):
    index = street_faces.PlanIndex(edges)
    used = set()
    budget = 0
    for leader, detect in candidates:
        tip = leader["tip"]
        layers = defaultdict(list)
        # A bounded search around the arrow, never a test on block origins.
        for e in index.near(tip, 25.0):
            layers[sources[e.handle]["source"]["layer"]].append(e)
        hits = []
        for group in layers.values():
            budget += len(group)
            street_ink._require(budget <= street_ink.MAX_EDGES)
            hits.extend(detect(group, tip))
        if len(hits) != 1:
            warnings.append(
                leader["leader"]
                + " · "
                + leader["text"]
                + " 원선 마감·구획 또는 단일 대응 미확인"
            )
            continue
        feature = hits[0]
        support = {
            (r["handle"], r["edge"], min(r["t0"], r["t1"]), max(r["t0"], r["t1"]))
            for q in feature["parts"]
            for r in q["edges"]
        }
        if frozenset(support) in used:
            warnings.append(
                leader["leader"]
                + " · 같은 경계를 가리키는 추가 인출선 · 중복 배치 보류"
            )
            continue
        used.add(frozenset(support))
        yield {
            **feature,
            "annotation": leader,
            "path": leader["leader"],
            "height_m": None,
            "area_m2": math.fsum(p["area_m2"] for p in feature["parts"]),
            "green": [],
        }


def read(plan, base, facility, matrix, fixtures, areas, kind):
    leaders = list(_leaders(facility, matrix))
    candidates = []
    placed = {
        leader["leader"]
        for s in fixtures
        for leader in s.get("canopy", {}).get("leaders", [])
    }
    for leader in leaders:
        label = street_book.compact(leader["text"])
        if label in {"앉음벽", "seatwall", "seatingwall"}:
            candidates.append((leader, street_faces.seat_wall))
        elif kind(label) == "pergola" and leader["leader"] not in placed:
            candidates.append((leader, street_faces.radial_canopy))
    if candidates:
        sources, edges = street_ink.read_edges(base, matrix)
        plan["features"] = list(_features(sources, edges, candidates, plan["warnings"]))
        plan["sources"] = street_ink.collect(sources, plan["features"])
    street_match.relate(plan, base, facility, matrix, fixtures, areas, leaders, kind)


def _digest(plan):
    data = {k: v for k, v in plan.items() if k != "content_sha256"}
    return hashlib.sha256(
        json.dumps(
            data,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf8")
    ).hexdigest()


def finish(plan, areas):
    """Annotate vertex coincidences only; a dependent hatch is not another survey."""
    check = [
        (a, j, e["start"])
        for a in areas
        if a["drawing"] == "green"
        for j, e in enumerate(a["source"]["edges"])
    ]
    work = 0
    for feature in plan["features"]:
        feature["green"] = []
        for i, part in enumerate(feature["parts"]):
            for j, edge in enumerate(part["edges"]):
                work += len(check)
                street_ink._require(work <= 4000000)
                for a, k, p in check:
                    d = math.dist(edge["points"][0], p)
                    if d <= street_ink.JOIN:
                        feature["green"].append(
                            {
                                "path": a["path"],
                                "vertex": k,
                                "part": i,
                                "corner": j,
                                "delta_m": d,
                                "hatches": [h["handle"] for h in a["hatches"]],
                            }
                        )
    return {**plan, "content_sha256": _digest(plan)}


def complete(layers):
    plan = (layers.get("annex") or {}).get("street")
    if not isinstance(plan, dict) or plan.get("edition") != EDITION:
        return False
    try:
        if plan.get("content_sha256") != _digest(plan):
            return False
        catalog = {r["source"]["handle"]: r["source"]["edges"] for r in plan["sources"]}
        if len(catalog) != len(plan["sources"]):
            return False
        paths = set()
        used = set()
        for feature in plan["features"]:
            if (
                feature["path"] in paths
                or feature["height_m"] is not None
                or not feature["parts"]
            ):
                return False
            paths.add(feature["path"])
            for part in feature["parts"]:
                n = sum(len(r["points"]) - 1 for r in part["edges"])
                if not part["triangles"] or any(
                    i < 0 or i >= n for t in part["triangles"] for i in t
                ):
                    return False
                for run in part["edges"] + part["braces"] + feature["coincident"]:
                    h = run["handle"]
                    if not 0 <= run["edge"] < len(catalog[h]):
                        return False
                    used.add(h)
        return used == catalog.keys()
    except (KeyError, TypeError, ValueError, IndexError):
        return False
