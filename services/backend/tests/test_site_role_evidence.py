"""Independent, synthetic drawing evidence. All sheets deliberately share registration."""

import ezdxf
import pytest

from services.backend.app import site_roles
from services.backend.tests.test_site_review import sheet


def page():
    doc = ezdxf.new("R2010", units=ezdxf.units.MM)
    doc.add_xref_def("unused/shared.dwg", "underlay")
    doc.modelspace().add_blockref("underlay", (0, 0))
    return doc, doc.layout()


@pytest.mark.parametrize("role", list(site_roles.LABEL))
def test_all_slots_have_independent_sheet_and_schedule_evidence(role):
    doc = sheet(ezdxf.new("R2010", units=ezdxf.units.MM), role)
    f = site_roles.inspect_sheet(doc)
    assert f["detected_role"] == role
    assert f["titles"] == f["headings"] == [role]
    assert f["metres_per_unit"] == pytest.approx(0.001)
    for slot in site_roles.LABEL:
        result = site_roles.classify(slot, f)
        assert result["status"] == ("verified" if slot == role else "conflict")


def test_sheet_attributes_multiline_and_foreign_xref_text():
    doc, p = page()
    other = doc.layouts.new("other")
    other.add_text("시설물 계획도")
    other.add_text("시설물 규격표")
    unused = doc.blocks.new("park")
    unused.add_text("시설물 규격표")
    x = doc.blocks.get("underlay")
    x.add_text("교목식재도")
    x.add_text("교목 수량표")
    p.add_blockref("underlay", (100, 0))
    hidden = doc.layers.new("closed")
    hidden.off()
    p.add_text("교목수량표", dxfattribs={"layer": "closed"})
    doc.blocks.new("paper")
    insert = p.add_blockref("paper", (0, 0))
    insert.add_attrib("Subject", "식 재 계 획 도 （관 목）")
    insert.add_attrib("Register", "ＺＺ－７９")
    p.add_mtext(r"관\P 목  규   격 표")
    p.add_text("수목 수량표")
    doc.layouts.set_active_layout(p.name)
    f = site_roles.inspect_sheet(doc)
    assert f["titles"] == f["headings"] == ["planting"]
    assert len(f["numbers"]) == 1 and "ZZ-79" in f["numbers"][0]
    assert site_roles.classify("planting", f)["status"] == "verified"


@pytest.mark.parametrize(
    ("name", "body", "status"),
    [
        ("", "수목 수량표", "unverified"),
        ("TREE PLANTING PLAN", "SHRUB SCHEDULE", "conflict"),
        ("시설물 계획도", "교목수량표", "conflict"),
        ("교목식재계획도", "수목 수량표", "unverified"),
        ("교목식재계획도", "교목수량표", "verified"),
        ("수량은 교목 식재 계획도 참조", "교목수량표", "unverified"),
        ("교목식재계획도", "비고란은 교목 수량표 참조", "unverified"),
        ("교목식재계획도 · 교목수량표", "", "unverified"),
        ("TREE PLANTING PLAN", "TREE SCHEDULE", "verified"),
    ],
)
def test_common_symbols_numbers_and_notes_do_not_identify_a_sheet(name, body, status):
    doc, p = page()
    doc.layers.new("TREE")
    model = doc.modelspace()
    doc.blocks.new("tree").add_circle((0, 0), 1)
    model.add_blockref("tree", (0, 0), dxfattribs={"layer": "TREE"})
    p.add_text("X-174")
    if name:
        p.add_text(name)
    if body:
        p.add_text(body)
    facts = site_roles.inspect_sheet(doc)
    assert site_roles.classify("primary", facts)["status"] == status


def test_unrelated_multisheet_titles_cannot_be_overridden_by_reason():
    doc = sheet(ezdxf.new("R2013", units=ezdxf.units.MM), "planting")
    doc.layout().add_text("시설 배치도")
    facts = site_roles.inspect_sheet(doc)
    assert facts["detected_role"] is None
    assert site_roles.classify("planting", facts)["status"] == "conflict"
