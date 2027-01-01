"""No captured files. Exercise the verifier with generated solids and defects."""

import json
import struct

import numpy as np
import pytest
from shapely import Polygon

from scripts.building_shells import inspect_shell
from scripts.verify_building_glb import shells, verify
from services.backend.app import detail_glb, export_geometry
from services.backend.tests.test_building_glb import snapshot
from services.backend.tests.test_detail_glb import package
from services.backend.tests.test_stepped_mesh import stepped


def pyramid(width=1.0):
    corners = np.array([[0, 0, 0], [width, 0, 0], [0, 3, 0], [1, 1, 2.0]])
    return corners[[[0, 2, 1], [0, 1, 3], [1, 2, 3], [2, 0, 3]]]


def test_exact_topology_is_independent_of_rounding():
    by_float = pyramid(2.0**-31)
    check = inspect_shell(by_float, decimals=[6, 12])
    assert check["ok"] and check["vertices"] == 4 and check["volume_m3"] > 0
    low, high = check["rounding_only"]
    assert low["merged_positions"] == 1 and low["multiple"] > 0
    assert high["merged_positions"] == high["multiple"] == 0
    # Actually modifying the original data must still fail.
    damaged = inspect_shell(by_float.round(6))
    assert not damaged["ok"] and damaged["degenerate"] > 0


def test_edges_alone_miss_two_shells_touching_at_a_vertex():
    a = pyramid()
    b = -a[:, ::-1]
    joined = inspect_shell(np.concatenate((a, b)))
    assert joined["open"] == joined["multiple"] == joined["unbalanced"] == 0
    assert joined["bad_vertex_links"] == 1 and not joined["ok"]
    separate = inspect_shell(np.concatenate((a, b - 1)))
    assert separate["components"] == 2 and not separate["ok"]


def test_missing_face_duplicate_winding_and_t_junction_are_distinct():
    a = pyramid()
    assert inspect_shell(a)["ok"]
    assert inspect_shell(a[:-1])["open"] == 3
    assert inspect_shell(np.concatenate((a, a[:1])))["duplicate"] == 1
    flipped = inspect_shell(a[:, ::-1])
    assert not flipped["ok"] and flipped["volume_m3"] < 0
    bad = a.copy()
    bad[0] = bad[0, ::-1]
    assert inspect_shell(bad)["reused"] == 3
    small = a.copy()
    small[0, 0] = (0.5, 0, 0)
    assert inspect_shell(small)["t_junctions"] > 0
    small[0, 0] = (0.5, 0, 2**-45)
    assert inspect_shell(small)["t_junctions"] == 0


@pytest.mark.parametrize("angle", [0, 37.25])
def test_glb_check_combines_zones_and_accepts_split_normals(angle):
    entity = stepped(angle=angle)
    expected = sum(
        Polygon(rings[0], rings[1:]).area * zone["floors"] * zone["floor_height_m"]
        for zone in entity["height_zones"]["zones"]
        for rings in (zone["rings"],)
    )
    normal = export_geometry.glb(snapshot(entity))
    detail = detail_glb.glb(*package(entity))
    for binary, groups in [(normal, 1), (detail, 3)]:
        result = verify(binary)
        assert result["ok"]
        report = result["buildings"][entity["entity_id"]]
        assert len(report["nodes"]) == groups
        assert report["volume_m3"] == pytest.approx(expected, rel=1e-6)
        assert any(
            primitive["raw_index_edges"]["open"]
            for node in report["nodes"]
            for primitive in node["primitives"]
        )
        assert all(
            not primitive["normal_conflicts"]
            for node in report["nodes"]
            for primitive in node["primitives"]
        )
    with pytest.raises(ValueError):
        verify(detail[:-8])


def transform_parent(data, transform):
    size = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20 : 20 + size])
    scene = doc["scenes"][doc["scene"]]
    doc["nodes"].append({"children": scene["nodes"], **transform})
    scene["nodes"] = [len(doc["nodes"]) - 1]
    header = json.dumps(doc).encode()
    header += b" " * (-len(header) % 4)
    n = len(data) + len(header) - size
    return (
        struct.pack("<4sIII4s", b"glTF", 2, n, len(header), b"JSON")
        + header
        + data[20 + size :]
    )


def test_glb_checker_applies_parent_matrix_and_translation_to_real_vertices():
    entity = stepped()
    original = detail_glb.glb(*package(entity))
    a = transform_parent(original, {"translation": [5, 3, -7], "scale": [1, 2, 1]})
    matrix = np.diag([1.0, 2.0, 1.0, 1.0])
    matrix[:3, 3] = [5, 3, -7]
    b = transform_parent(original, {"matrix": matrix.flatten(order="F").tolist()})

    def all_points(data):
        return np.concatenate([chunk for chunk, _ in shells(data)[entity["entity_id"]]])

    expected = all_points(original) * [1, 1, 2] + [5, 7, 3]
    np.testing.assert_allclose(all_points(a), expected, rtol=0, atol=1e-8)
    np.testing.assert_allclose(all_points(b), expected, rtol=0, atol=1e-8)
    assert verify(a)["ok"] and verify(b)["ok"]


def test_glb_checker_groups_by_entity_even_when_geometry_is_identical():
    first = stepped()
    other = stepped()
    other["entity_id"] = "reference-instance"
    output = verify(export_geometry.glb(snapshot(first, other)))
    assert output["ok"] and set(output["buildings"]) == {
        first["entity_id"],
        other["entity_id"],
    }
