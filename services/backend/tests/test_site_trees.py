"""Independent synthetic DXFs: no drawing, layer or project fixtures required."""

import ezdxf
import pytest

from services.backend.app.site_trees import POSITION_EPS_M, read_trees
from services.backend.app.store import checked

IDENTITY = [1, 0, 0, 0, 1, 0, 0, 0, 1]


def drawings(units=ezdxf.units.M):
    def new():
        doc = ezdxf.new("R2013", units=units)
        doc.appids.new("GARDEN")
        for name in ("Lime", "Pine"):
            doc.blocks.new(name + "_Glyph", base_point=(0.5, 0.5, 0)).add_circle(
                (0.5, 0.5), 0.5
            )
        return doc

    return new(), new()


def plant(
    layout,
    xy,
    *,
    raw="보리수",
    code="Lime",
    group="hedge",
    spec="H4.1xB22",
    habit=1,
    **attrs,
):
    ref = layout.add_blockref(code + "_Glyph", xy, dxfattribs=attrs)
    ref.set_xdata(
        "GARDEN",
        [
            (1000, group),
            (1000, ""),
            (1070, 0),
            (1070, habit),
            (1000, raw),
            (1000, code),
            (1000, code),
            (1000, code),
            (1000, "kind"),
            (1040, 0),
            (1040, 0),
            (1040, 0),
            (1040, 0),
            (1070, 0),
            (1070, 0),
            (1000, spec),
            (1040, 1.0),
        ],
    )
    return ref.dxf.handle


def read(tmp_path, docs, matrix=IDENTITY):
    files = [tmp_path / f"synthetic-{i}.dxf" for i in range(2)]
    for doc, path in zip(docs, files, strict=True):
        doc.saveas(path)
    result = read_trees(*files, matrix)
    for key, typename in (
        ("trees", "SiteTree"),
        ("differences", "SiteDifference"),
        ("schedule", "SiteSchedule"),
    ):
        for item in result[key]:
            checked(typename, item)
    return result


def test_only_reachable_distinct_placements_and_native_ocs_transform(tmp_path):
    a, b = drawings(units=ezdxf.units.MM)
    frame = [0, -0.001, 15, 0.001, 0, -3, 0, 0, 1]
    for doc in (a, b):
        plant(doc.blocks.new("Unused"), (500, 200))
        plant(doc.layout(), (300, 500))
    m = a.modelspace()
    # The negative extrusion maps the insertion point to (-1200, 500).
    plant(m, (1200, 500), extrusion=(0, 0, -1), rotation=90, xscale=-1000, yscale=1000)
    plant(m, (800, 500), xscale=1000, yscale=1000)
    group = b.blocks.new("Garden", base_point=(200, 300))
    nested = plant(group, (200, 700), xscale=1000, yscale=1000)
    parent = b.modelspace()
    refs = [
        parent.add_blockref(
            "Garden", (x, 500), dxfattribs={"rotation": 90, "xscale": -1}
        )
        for x in (-800, -800, 1200)
    ]
    result = read(tmp_path, (a, b), frame)
    t, u = result["trees"]
    assert not result["differences"]
    assert [t["match_path"], u["match_path"]] == [
        ref.dxf.handle + "/" + nested for ref in (refs[0], refs[-1])
    ]
    assert t["xy"] == pytest.approx([14.5, -4.2])
    assert u["match_xy"] == pytest.approx([14.5, -2.2])
    assert [(v["xy"][1] + 3) * 1000 for v in [t, u]] == pytest.approx([-1200, 800])
    assert t["symbol_m"] == 1 and t["width_m"] is None and t["height_m"] == 4.1


def test_schedule_name_recovery_and_credited_is_not_placed(tmp_path):
    a, b = drawings()
    for doc in (a, b):
        plant(doc.modelspace(), (1, 2), raw="??", spec="H4.2×W1.6×R9", habit=0)
        plant(doc.modelspace(), (4, 5), spec="H2.1xR15", yscale=2)
    paper = a.layout()
    for x, title in [(50, "인정수량"), (60, "실수량")]:
        paper.add_text(title).set_placement((x, 40))
    symbols = []
    for y, spec, extra in [(20, "H4.2xW1.6xR9", 2), (10, "H2.1xR15", 1)]:
        symbols.append(plant(paper, (0, y), spec=spec))
        for x, txt in [
            (10, "보리수"),
            (20, spec),
            (50, str(extra)),
            (60, "1"),
            (95, "100"),
        ]:
            paper.add_text(txt).set_placement((x, y))
    r = read(tmp_path, (a, b))
    # The same placements exist on both drawings, but only the approved
    # primary has a quantity legend. Do not silently reverse their roles.
    with pytest.raises(ValueError, match="SITE_PLANTING_ROLES"):
        read(tmp_path, (b, a))
    one, two = r["trees"]
    assert one["habit"] == "evergreen" and two["habit"] == "deciduous"
    assert one["raw_name"] == "??" and one["species"] == "보리수"
    assert one["width_m"] == 1.6 and two["width_m"] is None
    assert two["symbol_m"] is None
    assert [one["schedule"], two["schedule"]] == symbols
    assert [(x["listed"], x["placed"], x["credited"]) for x in r["schedule"]] == [
        (1, 1, 2),
        (1, 1, 1),
    ]


def test_one_to_one_exact_first_ambiguous_and_other_codes_are_not_guesses(tmp_path):
    a, b = drawings()
    eps = POSITION_EPS_M
    for x in [0, eps / 2, 1, 2, 3, 4, 5]:
        plant(a.modelspace(), (x, 0))
    for x in [0, 1 + eps / 4, 2 - eps / 4, 2 + eps / 4, 3 + 2 * eps]:
        plant(b.modelspace(), (x, 0))
    plant(b.modelspace(), (4, 0), code="Pine")
    plant(b.modelspace(), (5, 0), spec="H4.1xB12")
    r = read(tmp_path, (a, b))
    assert [x["match"] for x in r["trees"]] == [
        "exact",
        "unmatched",
        "tolerance",
        "ambiguous",
        "unmatched",
        "unmatched",
        "unmatched",
    ]
    matches = [i["match_path"] for i in r["trees"] if i["match_path"]]
    assert len(matches) == len(set(matches))
    assert len(r["differences"]) == 3
    assert all(g["distance_m"] is None for g in r["differences"])


def test_group_key_is_not_a_pairing_and_original_line_vertices_are_preserved(tmp_path):
    a, b = drawings()
    members = [plant(a.modelspace(), p) for p in [(1, 1), (4, 1), (7, 1)]]
    others = [plant(b.modelspace(), p) for p in [(7, 2), (4, 1), (1, 2)]]
    trace = a.modelspace().add_lwpolyline([(1, 2), (1, 1), (3, 4)], close=True)
    leader = a.modelspace().add_leader([(7, 1), (8, 2)])
    for item in (leader, trace):
        item.set_xdata(
            "GARDEN", [(1000, "hedge"), (1000, "line"), (1000, ""), (1000, "1")]
        )
    r = read(tmp_path, (a, b))
    (group,) = r["differences"]
    assert group["left"] == members[::2]
    assert [v["path"] for v in group["right"]] == others[::2]
    assert group["distance_m"] == 1
    line, arrow = group["leaders"]
    assert line["type"] == "LWPOLYLINE" and line["points"][0] == line["points"][-1] == [
        1,
        2,
    ]
    assert arrow["type"] == "LEADER" and arrow["points"][0] == [7, 1]


@pytest.mark.parametrize(
    "units,matrix",
    [
        (ezdxf.units.MM, IDENTITY),
        (0, IDENTITY),
        (ezdxf.units.M, [1, 1, 0, 0, 0, 0, 0, 0, 1]),
    ],
)
def test_units_or_invalid_frame_are_never_silently_rescaled(tmp_path, units, matrix):
    a, b = drawings()
    b.units = units
    with pytest.raises(ValueError, match="CAD_UNITS_REQUIRED"):
        read(tmp_path, (a, b), matrix)
