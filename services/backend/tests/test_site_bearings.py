"""Generated symbols only. No customer drawing, layer name or tested site angle."""

import math

import ezdxf
import pytest
from ezdxf.math import Vec3

from services.backend.app.site_bearings import read_bearings

IDENTITY = [1, 0, 0, 0, 1, 0, 0, 0, 1]


def named(doc):
    block = doc.blocks.new("North-Arrow", base_point=(3, 7))
    block.add_line((3, 5), (3, 9))
    block.add_line((2, 8), (3, 9))
    block.add_line((4, 8), (3, 9))
    return block


def compass(doc, slash=True):
    block = doc.blocks.new("Sketch", base_point=(1, 2))
    block.add_circle((1, 2), 5)
    block.add_line((-3, 2), (5, 2))
    block.add_line((1, -1), (1, 2))
    block.add_lwpolyline([(0, 8), (0, 10)])
    block.add_line((2, 10), (2, 8))
    if slash:
        block.add_line((0, 10), (2, 8))
    return block


def test_reachable_model_symbol_outer_inner_scale_and_rotated_scene():
    doc = ezdxf.new()
    block = named(doc)
    wrapper = doc.blocks.new("North", base_point=(-51, 6))
    wrapper.add_line((3, 4), (8, 4))
    nested = wrapper.add_blockref(block.name, (5, 9), dxfattribs={"rotation": 15})
    doc.blocks.new("Unused").add_blockref(block.name, (1, 2))
    outer = doc.modelspace().add_blockref(
        wrapper.name,
        (101, -100),
        dxfattribs={"rotation": 305, "xscale": 5, "yscale": 3},
    )
    # Nested anisotropic scale changes direction, so adding angles is insufficient.
    expected = 55 + math.degrees(
        math.atan2(-5 * math.sin(math.radians(15)), 3 * math.cos(math.radians(15)))
    )
    (row,) = read_bearings(doc, "base", [0, -2, 1e10, 2, 0, 7, 0, 0, 1])
    assert row["cad_azimuth_deg"] == pytest.approx(expected)
    assert row["azimuth_deg"] == pytest.approx((expected - 90) % 360)
    assert row["role"] == "base" and row["space"] == "model"
    assert row["path"] == f"{outer.dxf.handle}/{nested.dxf.handle}"
    assert row["definition"] == block.block_record_handle
    assert row["rotations_deg"] == [305, 15]
    assert row["viewport"] is row["twist_deg"] is None
    assert row["basis"] == "symbol"


@pytest.mark.parametrize("twist", [0, 23, -32])
def test_paper_compass_inverts_viewport_once_then_projects_to_scene(twist):
    doc = ezdxf.new()
    compass(doc)
    wrapper = doc.blocks.new("Frame")
    wrapper.add_blockref("Sketch", (2, 7), dxfattribs={"rotation": -12})
    paper = doc.layout()
    paper.add_blockref("Frame", (50, 60), dxfattribs={"rotation": -9})
    vp = paper.add_viewport((50, 60), (200, 200), (2, 7), 100)
    vp.dxf.view_twist_angle = twist
    (row,) = read_bearings(doc, "green", IDENTITY)
    assert row["space"] == "paper" and row["basis"] == "geometry"
    assert row["viewport"] == vp.dxf.handle
    assert row["twist_deg"] == twist
    assert row["cad_azimuth_deg"] == pytest.approx((21 + twist) % 360)
    assert row["azimuth_deg"] == row["cad_azimuth_deg"]
    v = math.radians(row["cad_azimuth_deg"])
    paper_dir = vp.get_transformation_matrix().transform_direction(
        Vec3(math.sin(v), math.cos(v), 0)
    )
    assert math.degrees(math.atan2(paper_dir.x, paper_dir.y)) == pytest.approx(21)


@pytest.mark.parametrize(
    "attrs,expected",
    [
        ({"rotation": 90}, 270),
        ({"rotation": 90, "extrusion": (0, 0, -1)}, 90),
        ({"rotation": 90, "yscale": -1}, 90),
        ({"rotation": 0}, 0),
    ],
)
def test_dxf_degrees_ocs_and_mirror(attrs, expected):
    doc = ezdxf.new()
    doc.modelspace().add_blockref(named(doc).name, (6, 8), dxfattribs=attrs)
    (row,) = read_bearings(doc, "base", IDENTITY)
    assert row["cad_azimuth_deg"] == pytest.approx(expected)


def test_ignore_unrelated_graphics_off_layers_external_and_cyclic_references():
    doc = ezdxf.new()
    m = doc.modelspace()
    m.add_blockref(compass(doc, slash=False).name, (3, 2))
    doc.blocks.new("North elevation").add_line((3, 0), (3, 8))
    m.add_blockref("North elevation", (3, 8))
    hidden = doc.layers.new("Hidden")
    hidden.off()
    m.add_blockref(named(doc).name, (0, 0), dxfattribs={"layer": "Hidden"})
    doc.blocks.new("Loop").add_blockref("Loop", (0, 0))
    m.add_blockref("Loop", (0, 0))
    doc.add_xref_def("synthetic-do-not-open.dxf", "North")
    m.add_blockref("North", (0, 0))
    assert read_bearings(doc, "base", IDENTITY) == []


def test_tilted_ambiguous_or_missing_viewport_is_not_a_model_bearing():
    doc = ezdxf.new()
    p = doc.layout()
    p.add_blockref(named(doc).name, (0, 0))
    assert read_bearings(doc, "facility", IDENTITY) == []
    first = p.add_viewport((0, 0), (100, 100), (0, 0), 50)
    first.dxf.view_direction_vector = (1, 0, 1)
    assert read_bearings(doc, "facility", IDENTITY) == []
    first.dxf.view_direction_vector = (0, 0, 1)
    p.add_viewport((0, 0), (50, 50), (0, 0), 10)
    assert read_bearings(doc, "facility", IDENTITY) == []


@pytest.mark.parametrize("matrix", [[1], [0] * 9, [math.nan, *IDENTITY[1:]]])
def test_invalid_calibration_retains_no_direction(matrix):
    doc = ezdxf.new()
    doc.modelspace().add_blockref(named(doc).name, (1, 2))
    assert read_bearings(doc, "base", matrix) == []
