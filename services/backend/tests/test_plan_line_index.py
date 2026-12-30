"""Optional plan-line export must index the coordinates a GLB reader actually sees."""

from services.backend.app.detail_exterior import add_exterior
from services.backend.app.detail_lines import add_lines
from services.backend.app.detail_mesh import Document


def draw(points, *, compact=True):
    # The first jig is 120m from this building's own local origin. The scene
    # origin is intentionally different so the other layer can retain a line
    # whose two ends would collapse in the building frame.
    doc = Document("test", [120, 0], {"display_assumptions": []})
    row = {
        "entity_id": "building",
        "base_m": 0,
        "paths": [
            {
                "id": str(i),
                "edges": [{"index": 0, "curved": len(xy) > 2, "points": xy}],
            }
            for i, xy in enumerate(points)
        ],
    }
    entity = {"geometry": {"rings": [[[0, 0]]]}, "label": "Test"}
    review = {"buildings": [row]}
    if compact:
        doc.scene["extras"]["detail_manifest"] = {"plan_encoding": "cad-plan-f32-v1"}
    unavailable = add_lines(doc, {"building": entity}, review)
    return doc, review, unavailable


def test_plan_pairs_share_float32_positions_but_keep_source_identity_and_direction():
    samples = [
        [[120, 0], [124, 0]],
        [[124.0000001, 0], [120.0000001, 0]],
        [[120, 0], [120.0000001, 0]],
        [[124, 0], [124, 0]],
        [[124, 0], [124.0000001, 0], [120, 0]],
        [[120, 0.00002], [124, 0.00002]],
    ]
    doc, review, omitted = draw(samples)
    assert omitted == {("building", str(i), 0) for i in (2, 3, 4)}
    (node,) = doc.doc["nodes"]
    paths = node["extras"]["paths"]
    edges = [p["edges"][0] for p in paths]
    assert [e["segments"] for e in edges] == [[1], [-1], [], [], [-1], [2]]
    assert [p["id"] for p in paths] == [str(i) for i in range(len(samples))]
    for i in (2, 3, 4):
        assert edges[i]["source_points_m"] == samples[i]
        assert edges[i]["omitted"] == [
            {"pair": 0, "reason": "coincident" if i == 3 else "float32"}
        ]
    assert all("omitted" not in p["edges"][0] for p in review["buildings"][0]["paths"])
    prim = doc.doc["meshes"][0]["primitives"][0]
    assert doc.doc["accessors"][prim["indices"]]["count"] == 4
    legacy, _, _ = draw(samples, compact=False)
    groups = legacy.doc["nodes"][0]["extras"]["paths"]
    assert groups[1]["edges"][0]["segments"] == [2]
    assert "omitted" not in groups[2]["edges"][0]


def test_fully_collapsed_building_does_not_emit_empty_mesh_or_dangling_plan_ref():
    tiny = [[120, 0], [120.0000001, 0]]
    doc, review, omitted = draw([tiny])
    assert not doc.doc["nodes"]
    (held,) = doc.scene["extras"]["building_line_holds"]
    assert held["paths"][0]["edges"][0]["source_points_m"] == tiny
    add_exterior(
        doc,
        {
            "paths": [{"edges": [{"start": tiny[0], "end": tiny[1]}]}],
            "tiles": [],
            "edition": "test",
        },
        review,
        unavailable=omitted,
    )
    (node,) = doc.doc["nodes"]
    (edge,) = node["extras"]["paths"][0]["edges"]
    assert "plan_ref" not in edge and edge["segments"] == [1]
