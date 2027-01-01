"""Small analytic edge cases. No project geometry or expected reader output."""

import math

import pytest

from services.backend.app.exterior_evidence import associate
from services.backend.app.exterior_geometry import curve


def trace(name, kind, edge):
    return {"id": name, "handle": name, "kind": kind, "edges": [edge]}


def segment(a, b):
    return {"start": a, "end": b}


def crescent(x=0.0, y=0.0, start=-0.028, sweep=0.056):
    def p(t):
        return [x + 2 * math.cos(t), y + 2 * math.sin(t)]

    return curve(p(start), p(start + sweep), [x, y], sweep)


def shell(x0, x1, low=-0.25, high=0.25, *, pilotis=False):
    return {
        "entity_id": "building",
        "pilotis": pilotis,
        "geometry": {
            "rings": [[[x0, low], [x1, low], [x1, high], [x0, high], [x0, low]]]
        },
    }


def relate(paths, building, green=None):
    return associate(
        {"paths": paths, "tiles": [], "notes": []},
        {"paths": green or []},
        [building],
    )


@pytest.mark.parametrize("gap", [0.0, 0.2, 0.9999, 1.0, 1.0001])
def test_arc_crown_at_discovery_boundary(gap):
    # The only chord in the coarse index lies 0.784 mm inside the circle.
    edge = trace("crown", "ARC", crescent())
    found = relate([edge], shell(2 + gap, 4))["paths"]
    if gap > 1:
        assert not found
    else:
        (target,) = found
        (relation,) = target["relations"]
        assert relation["distance_m"] == pytest.approx(gap, abs=1e-10)
        assert relation["reason"] == ("near" if gap else "crosses")


def test_chord_cannot_pull_a_distant_building_into_the_candidate_set():
    edge = trace("crown", "LWPOLYLINE", crescent())
    assert not relate([edge], shell(0.1, 0.9998, -0.01, 0.01))["paths"]


@pytest.mark.parametrize("gap", [0.01995, 0.02005, 0.012])
def test_tangent_join_uses_the_nearest_finite_point_and_retains_vertex_gap(gap):
    paths = []
    for n in (2, 4):
        paths += [
            trace(f"line{n}", "LINE", segment([n, 4], [n, 0])),
            trace(
                f"arc{n}",
                "ARC",
                curve([n, 0], [0, -n], [0, 0], -math.pi / 2),
            ),
        ]
    paths.append(
        trace(
            "rim",
            "LWPOLYLINE",
            crescent(4 + gap, 4, math.pi + 0.028, -0.056),
        )
    )
    (profile,) = relate(paths, shell(1, 5, -1, 4, pilotis=True))["profiles"]
    left = next(s for s in profile["sides"] if s["line"] == "line2")
    connections = [r for r in left["connections"] if r["path_id"] == "rim"]
    if gap > 0.02:
        assert not connections
    else:
        (hit,) = connections
        assert hit["nearest"] == pytest.approx([2 + gap, 4], abs=1e-10)
        assert hit["gap_m"] == pytest.approx(gap, abs=1e-10)
        assert hit["vertex_gap_m"] > 0.05


def test_reverse_arc_on_second_drawing_does_not_inherit_index_sag():
    a = trace("source", "ARC", crescent())
    b = trace("other", "LWPOLYLINE", crescent(start=0.028, sweep=-0.056))
    p = relate([a], shell(2.15, 3), [b])
    assert len(p["matches"]) == 1
    assert p["matches"][0]["reversed"]
    by_id = {r["id"]: r["relations"][0] for r in p["paths"]}
    assert by_id["other"]["reason"] == "partial"
    assert by_id["other"]["distance_m"] == pytest.approx(0.15, abs=1e-10)


def test_hole_and_finite_ends_are_not_filled_or_extended():
    ring = shell(-5, 5, -5, 5)
    hole = shell(-2.5, 2.5, -2.5, 2.5)["geometry"]["rings"][0]
    ring["geometry"]["rings"].append(hole)
    half = trace("inner", "ARC", crescent(start=0.4, sweep=math.pi * 0.21))
    rev = trace("inner2", "ARC", crescent(start=-0.4, sweep=-math.pi * 0.21))
    # The infinite circle could touch x=2. The finite arcs stop short.
    output = relate([half, rev], ring, [trace("boundary", "ARC", half["edges"][0])])
    expected = 2.5 - 2 * math.cos(0.4)
    assert len(output["paths"]) == 3
    for path in output["paths"]:
        assert path["relations"][0]["distance_m"] == pytest.approx(expected)


def test_mixed_path_crossing_with_both_endpoints_outside_and_full_circle():
    path = trace("combined", "LWPOLYLINE", crescent(start=-1.3, sweep=2.6))
    start = path["edges"][0]["start"]
    path["edges"].insert(0, segment([0, -3], start))
    ring = trace("ring", "CIRCLE", crescent(start=0.4, sweep=math.tau))
    result = relate([path, ring], shell(1.91, 1.94, 0, 0.75))
    assert len(result["paths"]) == 2
    for p in result["paths"]:
        assert p["relations"][0]["reason"] == "crosses"
        assert p["relations"][0]["distance_m"] == 0


def test_near_only_on_full_arc_or_infinite_straight_extension():
    edge = trace("segment", "ARC", crescent())
    # The arc doesn't reach this end of the finite shell edge.
    d = relate([edge], shell(1.9, 2.2, 0.55, 1.1))["paths"][0]
    assert d["relations"][0]["distance_m"] == pytest.approx(0.55 - 2 * math.sin(0.028))
    assert not relate([edge], shell(-2.5, -1.5))["paths"]


def test_work_budget_bounded_even_for_shared_paths():
    from shapely.geometry import Polygon

    from services.backend.app.exterior_distance import GapBudget

    path = trace("circle", "CIRCLE", crescent(sweep=math.tau))
    area = Polygon(shell(1.0, 1.1)["geometry"]["rings"][0])
    with pytest.raises(ValueError, match="DXF_RESOURCE_LIMIT"):
        GapBudget(4).distance(path, None, area)
