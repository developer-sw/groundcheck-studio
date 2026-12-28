"""Synthetic drawings only. Exercise the real isolated reader's data path."""

import json
from collections import Counter
from zipfile import ZipFile

import ezdxf
import pytest
from shapely import Point, Polygon

from services.backend.app import (
    site_bearings,
    site_ground,
    site_parser,
    site_review,
    site_trees,
)
from services.backend.tests.test_site_trees import IDENTITY, drawings, plant


def bundle(tmp_path, mismatch=False):
    path = tmp_path / "site.zip"
    docs = [ezdxf.new(units=ezdxf.units.M) for _ in range(3)]
    primary, planting = drawings()
    for tree_map in (primary, planting):
        plant(tree_map.modelspace(), (12, 4))
    base, green, facility = docs
    with ZipFile(path, "w") as z:
        z.writestr("matrix", json.dumps(IDENTITY))
        for role, doc in zip(
            site_review.ROLES, (base, green, primary, planting, facility), strict=True
        ):
            if role != "base":
                name = "Other" if mismatch and role == "facility" else "Shell"
                doc.add_xref_def("unread.dwg", name)
                doc.modelspace().add_blockref(name, (0, 0))
            filename = tmp_path / (role + ".dxf")
            doc.saveas(filename)
            z.write(filename, role)
    return path


def test_shared_decode_retains_full_layers_and_order(tmp_path, monkeypatch):
    source = bundle(tmp_path)
    paths = [tmp_path / (role + ".dxf") for role in site_review.ROLES]
    base, green, primary, planting, facility = paths
    expected = {
        **site_trees.read_trees(primary, planting, IDENTITY),
        **site_ground.read_ground(base, green, planting, facility, IDENTITY),
        "bearings": [
            mark
            for path in paths
            for mark in site_bearings.read_bearings(
                ezdxf.readfile(path), path.stem, IDENTITY
            )
        ],
    }
    reads = Counter()
    original = ezdxf.readfile

    def traced(path, *args, **kw):
        reads[path.stem, kw.get("errors")] += 1
        return original(path, *args, **kw)

    monkeypatch.setattr(ezdxf, "readfile", traced)
    assert site_parser.read_study(source) == expected
    assert reads == Counter(
        (role, "strict" if role in ("primary", "planting") else None)
        for role in site_review.ROLES
    )


def test_malformed_text_keeps_both_decoding_policies(tmp_path, monkeypatch):
    source = bundle(tmp_path)
    expected = site_parser.read_study(source)
    original = ezdxf.readfile
    reads = []

    def legacy(path, *args, **kw):
        if path.stem == "planting":
            reads.append(kw.get("errors"))
            if kw.get("errors") == "strict":
                raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad code point")
        return original(path, *args, **kw)

    monkeypatch.setattr(ezdxf, "readfile", legacy)
    assert site_parser.read_study(source) == expected
    assert reads == ["strict", None, "replace"]


def test_shared_decode_still_rejects_inconsistent_reference(tmp_path):
    with pytest.raises(ValueError, match="CAD_XREF_MISMATCH"):
        site_parser.read_study(bundle(tmp_path, mismatch=True))


def test_vector_clearance_retains_source_order_and_distances():
    buildings = [
        {
            "entity_id": str(i),
            "geometry": {"rings": [[[i, 0], [i + 2, 0], [i + 2, 2], [i, 2], [i, 0]]]},
        }
        for i in range(4)
    ]
    trees = [
        {"path": str(i), "xy": [i / 10, 0.8], "symbol_m": 1 if i % 3 else None}
        for i in reversed(range(62))
    ]
    expected = []
    for tree in trees:
        point = Point(tree["xy"])
        for building in buildings:
            shape = Polygon(building["geometry"]["rings"][0])
            inside = shape.contains(point)
            overlap = max(
                0.0, (tree["symbol_m"] or 0) / 2 - point.distance(shape.boundary)
            )
            if inside or overlap > 1e-8:
                expected.append(
                    {
                        "entity_id": building["entity_id"],
                        "path": tree["path"],
                        "center_inside": inside,
                        "symbol_overlap_m": overlap,
                    }
                )
    assert site_review.outline_checks(trees, buildings) == expected
    assert not site_review.outline_checks(trees, [])
    assert not site_review.outline_checks([], buildings)
