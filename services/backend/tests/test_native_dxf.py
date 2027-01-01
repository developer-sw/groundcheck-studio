"""A native metric point remains an editable point after an approved move."""

import io

import ezdxf

from services.backend.app.export_geometry import dxf


def test_native_point_roundtrip():
    source = {
        "source_layer": "Survey",
        "handle": "3E",
        "entity_type": "POINT",
        "insert_path": [],
    }
    e = {
        "layer_id": "ref",
        "entity_id": "unique",
        "kind": "reference",
        "evidence_ids": ["anchor"],
        "properties": [],
        "geometry": {"type": "point", "coordinates": [4, 7.25]},
    }
    snap = {
        "view": {},
        "docs": {"scene": {"entities": [e]}},
        "cad_elements": {"id": source},
        "evidence": [
            {
                "evidence_id": "anchor",
                "candidate_id": "id",
                "locator_type": "dxf_entity",
                "source_version_id": "version",
            }
        ],
        "context": {"scene_revision_id": "published"},
    }
    data, links, _ = dxf(snap, {})
    doc = ezdxf.read(io.StringIO(data.decode()))
    assert [(item.dxftype(), item.dxf.layer) for item in doc.modelspace()] == [
        ("POINT", "Survey")
    ]
    point = doc.modelspace()[0]
    assert tuple(point.dxf.location) == (4, 7.25, 0)
    assert (
        links[0]["source_handle"] == "3E"
        and point.get_xdata("GROUNDCHECK")[0].value == "unique"
    )
    source["source_layer"] = "wrong/name"
    data, _, _ = dxf(snap, {})
    assert (
        ezdxf.read(io.StringIO(data.decode()))
        .modelspace()[0]
        .dxf.layer.startswith("GC_")
    )
