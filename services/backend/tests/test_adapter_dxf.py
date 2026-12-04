import io
import math
from pathlib import Path

import ezdxf
import pytest

from services.backend.app.adapters.dxf import parse

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures/imports/dxf"


def model_points(part, factor):
    geom = part["geometry"]
    points = geom["rings"][0] if geom["type"] == "polygon" else geom["coordinates"]
    return [(x * factor, y * factor) for x, y in points]


@pytest.mark.parametrize("unit,factor", [("m", 1.0), ("mm", 0.001)])
def test_modelspace_units_handles_and_reviewable_semantics(unit, factor):
    data = (FIXTURES / f"landscape-{unit}.dxf").read_bytes()
    result = parse(data)
    assert (result["unit"], result["metres_per_unit"], result["axis"]) == (unit, factor, "y_up")
    items = result["items"]
    assert len({i["key"] for i in items}) == len(items) == 7
    assert {e["layer"] for e in items} <= set(result["layers"])
    by_key = {i["key"]: i for i in items}
    assert parse(data)["items"] == items
    assert model_points(by_key["35"], factor) == [(1, 1), (11, 1)]
    assert model_points(by_key["36"], factor) == [(2, 2), (7, 2), (7, 5), (2, 5), (2, 2)]
    nested = by_key["40/3E/3A"]
    assert nested["attributes"]["handle"] == "3A"
    assert nested["attributes"]["block_names"] == ["BAY_FRAME", "BAY_DETAIL"]
    assert nested["attributes"]["source_layer"] == "0" and nested["layer"] == "BAY"
    start, end = model_points(nested, factor)
    assert start == pytest.approx((12, 4)) and end == pytest.approx((12, 8))
    matrix = nested["attributes"]["block_to_model_row_major"]
    for local_x, expected in [(1, start), (3, end)]:
        vertex = [local_x / factor, 2 / factor, 0, 1]
        projected = [sum(v * matrix[i * 4 + j] for i, v in enumerate(vertex)) for j in (0, 1)]
        assert [v * factor for v in projected] == pytest.approx(expected)
    text = by_key["42"]
    assert text["quote"] == "검수용 보행선" and text["geometry"] is None
    assert [n * factor for n in text["attributes"]["source_anchor"]] == [1, 2]
    assert by_key["45"]["attributes"]["unsupported"] and result["unsupported_count"] == 1
    assert any("45 (SOLID)" in warning for warning in result["warnings"])
    assert all(
        part["locator_type"] == "dxf_entity" and part["locator"] == part["key"] for part in items
    )

    circle = model_points(by_key["43"], factor)
    assert circle[0] == circle[-1]
    for point, nxt in zip(circle, circle[1:]):
        midpoint = ((point[0] + nxt[0]) / 2, (point[1] + nxt[1]) / 2)
        assert abs(1.5 - math.dist(point, (20, 4))) < 1e-8
        assert 1.5 - math.dist(midpoint, (20, 4)) <= 0.005
    bulge = model_points(by_key["44"], factor)
    assert bulge[0] == (1, 8) and bulge[-1] == (3, 8)
    assert max(y for _, y in bulge) == pytest.approx(9, abs=0.005)
    assert all(
        "curve approximated" in by_key[key]["attributes"]["warnings"] for key in ("43", "44")
    )


def test_unitless_3d_polyline_and_binary_dxf():
    doc = ezdxf.new("R2010", units=0)
    doc.modelspace().add_polyline3d([(2, 3, 1), (4, 5, 6)])
    data = io.BytesIO()
    doc.write(data, fmt="bin")
    result = parse(data.getvalue())
    assert result["metres_per_unit"] is None and result["unit"] == "unknown"
    (part,) = result["items"]
    assert part["geometry"]["coordinates"] == [[2, 3], [4, 5]]
    assert part["attributes"]["source_z_range"] == [1, 6]
    assert any("calibration required" in warning for warning in result["warnings"])


def test_corrupt_input_and_unresolved_block():
    with pytest.raises(ValueError, match="^DXF_CORRUPT$"):
        parse(b"not a DXF document")
    doc = ezdxf.new()
    doc.modelspace().add_blockref("unresolved", (0, 0))
    data = io.StringIO()
    doc.write(data)
    result = parse(data.getvalue().encode("utf8"))
    assert result["unsupported_count"] == 1
    assert result["items"][0]["geometry"] is None
    assert any("missing or external block" in warning for warning in result["warnings"])


def test_text_alignment_points_in_modelspace_and_legacy_interpretation():
    sample = (FIXTURES / "text-alignment-m.dxf").read_bytes()
    old = {i["quote"]: i for i in parse(sample, version=1)["items"]}
    current = {i["quote"]: i for i in parse(sample)["items"]}
    assert old["보행 폭 2m"]["attributes"]["source_anchor"] == [0, 0]
    for label, (alignment, anchor) in {
        "보행 폭 2m": ("RIGHT", [53, 27]),
        "LEFT": ("LEFT", [1, 2]),
        "CENTER": ("CENTER", [47, 31]),
        "OCS RIGHT": ("RIGHT", [-5, 9]),
        "BLOCK CENTER": ("MIDDLE_CENTER", [14, 16]),
        "BLOCK FIT": ("FIT", [17, 16]),
        "BLOCK ALIGNED": ("ALIGNED", [14, 10]),
    }.items():
        item = current[label]
        assert item["key"] == old[label]["key"] == item["locator"]
        assert item["geometry"] is None
        attrs = item["attributes"]
        assert attrs["text_alignment"] == alignment
        assert attrs["source_anchor"] == pytest.approx(anchor)
    for label, expected in {
        "BLOCK FIT": [[17, 12], [17, 20]],
        "BLOCK ALIGNED": [[20, 10], [8, 10]],
    }.items():
        attrs = current[label]["attributes"]
        assert attrs["block_names"] == ["LABELS"]
        start, end = attrs["source_baseline"]
        assert start == pytest.approx(expected[0]) and end == pytest.approx(expected[1])
    assert old["LEFT"]["attributes"]["source_anchor"] == [1, 2]
    with pytest.raises(ValueError, match="^ADAPTER_VERSION_UNAVAILABLE$"):
        parse(sample, version=8000)
