"""Independent design values for the two hand-authored IFC4 test files."""

import base64
import json

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element
import pytest
from shapely import Polygon

from services.backend.app.adapters.ifc import parse
from services.backend.app.store import ROOT

FILES = ROOT / "fixtures/imports/ifc"
SLAB = "2Rk6dWkVj0kxqQyWmR4T02"
PROXY = "2Rk6dWkVj0kxqQyWmR4T05"


@pytest.mark.parametrize(("unit", "scale"), [("m", 1), ("mm", 0.001)])
def test_units_nested_placements_property_and_assets(unit, scale):
    source = (FILES / f"landscape-{unit}.ifc").read_bytes()
    result = parse(source)
    json.dumps(result, allow_nan=False)
    assert result["unit"] == unit and result["metres_per_unit"] == scale
    assert result["axis"] == "y_up" and len(result["items"]) == 2
    slab = next(i for i in result["items"] if i["key"] == SLAB)
    assert slab["layer"] == "PAVING" and slab["locator"] == SLAB
    attributes = slab["attributes"]
    assert attributes["ifc_class"] == "IfcSlab" and attributes["step_id"] == 20
    assert attributes["properties"]["Pset_GroundCheck"]["MaterialLabel"] == "Recycled stone"
    assert attributes["height_datum"] is None
    assert [r[3] * scale for r in attributes["placement"][:3]] == pytest.approx([7, 22, 1.5])
    # Local 4 x 2 x 0.4 extrusion; parent translates (10,20,1) and rotates 90°.
    # Child offset (2,3,0.5) then gives model centre (7,22), base 1.5m.
    outline = Polygon([[x * scale, y * scale] for x, y in slab["geometry"]["rings"][0]])
    assert outline.bounds == pytest.approx((6, 20, 8, 24))
    assert outline.area == pytest.approx(8)
    mesh = slab["mesh"]
    assert len(mesh["triangles"]) == 12 and len(mesh["vertices"]) == 8
    z = [v[2] * scale for v in mesh["vertices"]]
    assert [min(z), max(z)] == pytest.approx([1.5, 1.9])
    assert all(0 <= i < len(mesh["vertices"]) for face in mesh["triangles"] for i in face)

    raw = base64.b64decode(slab["canonical"]["content_b64"], validate=True)
    assert raw != source and slab["canonical"]["format"] == "ifc_shape"
    subset = ifcopenshell.file.from_string(raw.decode("utf8"))
    element = subset.by_guid(SLAB)
    assert len(subset.by_type("IfcProduct")) == 1
    assert element.Representation.Representations[0].Items[0].is_a("IfcExtrudedAreaSolid")
    regenerated = ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(), element)
    assert len(regenerated.geometry.faces) == 36
    assert (
        ifcopenshell.util.element.get_psets(element)["Pset_GroundCheck"]["MaterialLabel"]
        == "Recycled stone"
    )
    assert subset.header.file_name.time_stamp == "2026-12-04T00:00:00"

    unsupported = next(i for i in result["items"] if i["key"] == PROXY)
    assert (
        unsupported["geometry"] is None
        and unsupported["attributes"]["reason"] == "IFC_NO_REPRESENTATION"
    )
    assert result["unsupported_count"] == 1 and any(PROXY in w for w in result["warnings"])


def test_unknown_units_and_corrupt_step():
    source = (FILES / "landscape-m.ifc").read_bytes()
    source = source.replace(b"(#5),#7);", b"(#5),$);")
    result = parse(source)
    assert result["unit"] == "unknown" and result["metres_per_unit"] is None
    assert "IFC_LENGTH_UNIT_UNKNOWN" in result["warnings"]
    with pytest.raises(ValueError, match="IFC_CORRUPT"):
        parse(source[:250])
