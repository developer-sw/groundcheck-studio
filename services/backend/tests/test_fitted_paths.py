"""Small independent drawing primitives. No project-specific layer, vertex count or handle."""

from io import BytesIO

import ezdxf
import pytest
from ezdxf.math import Matrix44

from services.backend.app import site_facilities
from services.backend.app.adapters.dxf import Unsupported, parse
from services.backend.app.site_regions import read_region

FRAME = (1, 0, 0, 0, 1, 0, 0, 0, 1)
DISPLAY = [(0, 0), (3, 0), (3, 1), (0, 2)]
CAGE = [(-1, -1), (4, -1), (4, 2), (-1, 3)]


def fitted(layout, *, closed=True, display=DISPLAY, mask=8):
    records = [(CAGE[0], 16 | 2), *((p, mask) for p in display)]
    records += [(p, 16) for p in CAGE[1:]]
    curve = layout.add_polyline2d([p for p, _ in records], close=closed)
    curve.dxf.flags |= 4 | 128
    curve.dxf.smooth_type = 6
    for vertex, (_, flags) in zip(curve.vertices, records, strict=True):
        vertex.dxf.flags = flags
    return curve


def data(doc):
    stream = BytesIO()
    doc.write(stream, fmt="bin")
    return stream.getvalue()


def stroke(line, **kw):
    return [(p.x, p.y) for p in site_facilities._stroke(line, 0.002, **kw)]


@pytest.mark.parametrize("closed", [False, True])
def test_stroke_is_display_sequence_and_closes_only_by_flag(closed):
    curve = fitted(ezdxf.new().modelspace(), closed=closed, mask=8 | 2)
    original = [p.dxfattribs() for p in curve.vertices]
    assert stroke(curve) == DISPLAY + (DISPLAY[:1] if closed else [])
    assert [p.dxfattribs() for p in curve.vertices] == original
    if closed:
        assert read_region(curve, FRAME).area == pytest.approx(4.5)
    else:
        with pytest.raises(Unsupported):
            read_region(curve, FRAME)


def test_duplicate_records_and_coincident_control_keep_distinct_source_roles():
    doc = ezdxf.new(units=6)
    samples = [DISPLAY[0], *DISPLAY, DISPLAY[0]]
    e = fitted(doc.modelspace(), display=samples)
    e.vertices[0].dxf.location = DISPLAY[0]
    assert stroke(e) == DISPLAY + DISPLAY[:1]
    assert len(e.vertices) == len(samples) + len(CAGE)
    item = parse(data(doc))["items"][0]
    trace = item["attributes"]["polyline_fit"]
    assert trace["flags"] == 133
    assert len(trace["records"]) == len(e.vertices)
    assert [v["flags"] for v in trace["records"]] == [v.dxf.flags for v in e.vertices]
    assert [v["handle"] for v in trace["records"]] == [v.dxf.handle for v in e.vertices]
    assert trace["records"][0]["point"] == trace["records"][1]["point"]
    assert trace["display_indices"] == [1, 3, 4, 5, 6]


@pytest.mark.parametrize("mode", ["none", "mixed", "unmarked", "too_few", "orphan"])
def test_broken_fit_is_never_displayed_as_the_control_cage(mode):
    doc = ezdxf.new(units=6)
    curve = fitted(doc.modelspace(), display=[] if mode == "none" else DISPLAY)
    if mode == "mixed":
        curve.vertices[1].dxf.flags |= 16
    if mode == "unmarked":
        curve.vertices[2].dxf.flags = 0
    if mode == "too_few":
        for v in curve.vertices[2:5]:
            v.dxf.flags = 16
    if mode == "orphan":
        curve.dxf.flags &= ~4
    with pytest.raises(Unsupported, match="fit"):
        stroke(curve)
    with pytest.raises(Unsupported):
        read_region(curve, FRAME)
    row = parse(data(doc))["items"][0]
    assert row["geometry"] is None
    assert row["attributes"]["unsupported"]
    assert "fit" in row["attributes"]["warnings"][0]


def test_curve_fit_flags_keep_through_points_and_generated_vertices():
    e = ezdxf.new().modelspace().add_polyline2d(DISPLAY)
    e.dxf.flags |= 2 | 128
    for v, f in zip(e.vertices, [2, 1, 1 | 2, 0], strict=True):
        v.dxf.flags = f
    assert stroke(e) == DISPLAY
    e.dxf.flags |= 4
    with pytest.raises(Unsupported):
        stroke(e)


def test_nested_mirrored_nonuniform_insert_keeps_source_order_and_winding():
    doc = ezdxf.new(units=6)
    leaf = doc.blocks.new("leaf", base_point=(2, 3))
    e = fitted(leaf)
    cluster = doc.blocks.new("cluster", base_point=(7, -1))
    inner = cluster.add_blockref(
        "leaf", (4, -8), dxfattribs={"rotation": 31, "yscale": -2.0}
    )
    outer = doc.modelspace().add_blockref(
        "cluster", (-6, 13), dxfattribs={"rotation": 67, "xscale": 0.25}
    )
    content = data(doc)
    current = parse(content)
    ring = current["items"][0]["geometry"]["rings"][0]
    matrix = inner.matrix44() @ outer.matrix44()
    expected = list(matrix.transform_vertices(DISPLAY + DISPLAY[:1]))
    assert len(ring) == len(expected)
    for p, v in zip(ring, expected, strict=True):
        assert p == pytest.approx([v.x, v.y])
    inst = parse(content, version=5)
    ref = inst["items"][0]["attributes"]
    (child,) = inst["cad_definitions"][ref["definition_id"]]["placements"]
    (path,) = inst["cad_definitions"][child["definition_id"]]["paths"]
    assert path["handle"] == e.dxf.handle
    assert path["fit"]["display_indices"] == [1, 2, 3, 4]
    assert e.dxf.handle not in inst["cad_straight_paths"]
    actual = Matrix44(child["transform"]) @ Matrix44(ref["transform"])
    assert len(path["points"]) == len(expected)
    assert all(
        v.isclose(w)
        for v, w in zip(
            actual.transform_vertices(path["points"]), expected, strict=True
        )
    )
    # Existing immutable editions reproduce the legacy sequence.
    assert len(parse(content, version=2)["items"][0]["geometry"]["rings"][0]) == 9
    legacy = parse(content, version=3)["cad_definitions"][child["definition_id"]]
    assert len(legacy["paths"][0]["points"]) == 9


def test_site_reader_pins_previously_mixed_line_independently_of_new_display():
    doc = ezdxf.new(units=6)
    curve = fitted(doc.modelspace())
    curve.dxf.layer = "보행계획"
    previous = site_facilities.read_plan(doc, ezdxf.new(), FRAME, [], reader_version=1)
    new = site_facilities.read_plan(doc, ezdxf.new(), FRAME, [])
    assert len(previous["lines"][0]["points"]) == 9
    assert new["lines"][0]["points"] == [list(p) for p in DISPLAY + DISPLAY[:1]]
    assert previous["areas"] == new["areas"] == []


def test_reimport_preserves_the_original_display_definition_and_job(
    client, monkeypatch
):
    from services.backend.app import import_jobs, worker
    from services.backend.app.store import checked
    from services.backend.tests.test_cad_sources import import_cad
    from services.backend.tests.test_import_flow import new_project
    from services.backend.tests.test_projects import write

    project = new_project(client)
    doc = ezdxf.new(units=6)
    part = doc.blocks.new("fitted-symbol")
    curve = fitted(part)
    doc.modelspace().add_blockref(part.name, (5, 7))
    with monkeypatch.context() as legacy:
        legacy.setattr(import_jobs, "DXF_INSTANCES", 3)
        src, old = import_cad(client, project, "placed.dxf", data(doc))
    sid = src["source_version_id"]
    target = project + "/sources/" + sid + "/cad-definitions"
    before = client.get(target)
    assert before.status_code == 200
    request = {
        "source_version_id": sid,
        "mapping_profile_id": None,
        "calibration_version_id": None,
        "cad_mode": "instances",
    }
    new = write(client, "POST", project + "/imports", request).json()["job_id"]
    assert new != old and worker.run_one()
    assert write(client, "POST", project + "/imports", request).json()["job_id"] == new
    assert client.get(project + "/imports/" + old).json()["adapter_version"] == 3
    assert client.get(project + "/imports/" + new).json()["adapter_version"] == 5
    assert client.get(target).content == before.content
    assert client.get(target, params={"reader_version": 3}).content == before.content
    refreshed = client.get(target, params={"reader_version": 5})
    assert refreshed.headers["etag"] != before.headers["etag"]

    def path(response):
        definitions = checked("CadDefinitionSet", response.json())["definitions"]
        return next(
            p
            for d in definitions
            for p in d["paths"]
            if p["handle"] == curve.dxf.handle
        )

    assert len(path(before)["points"]) == 9
    assert len(path(refreshed)["points"]) == 5
    assert "fit" not in path(before) and len(path(refreshed)["fit"]["records"]) == 8
