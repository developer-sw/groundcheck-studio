"""Independent metre-based DXF of a rotated block and two optional annexes."""

import ezdxf


def drawing(*, annexes=True, real_gap=0, levels=(13, 13, 10, 7), second=True):
    doc = ezdxf.new("R2013", units=ezdxf.units.M)
    model = doc.modelspace()
    for name in ("FACES", "LEVELS", "NAMES", "NOTES", "GRID", "PAVING"):
        doc.layers.new(name)
    block = doc.blocks.new("Courtyard", base_point=(-5, -4))
    block.add_lwpolyline([(0, 0), (30, 0), (30, 8), (0, 8)], close=True)

    def edge(x, start, end):
        block.add_line((x, start), (x, end), dxfattribs={"layer": "GRID"})

    edge(6, 0, 8)
    edge(6, 8, 0)
    # The two independently drawn chains have staggered junctions. The
    # smaller cross-pairs fill both apparent 0.6 mm gaps unless interrupted.
    for y0, y1 in [(0, 2.5006), (2.5006 + real_gap, 4.2), (4.2, 8)]:
        edge(12, y0, y1)
    for y0, y1 in [(0, 2.5), (2.5, 4.1994), (4.1994, 8)]:
        edge(12, y1, y0)
    edge(22, 0.012, 3.6)
    edge(22, 3.6, 0.012)
    edge(22.053, 3.6, 8)
    # Unclosed hatch: unusable as a surface but its straight edge is present.
    hatch = block.add_hatch(dxfattribs={"layer": "PAVING"})
    hatch.paths.add_edge_path().add_line((22, 0.05), (22, 3.2))
    # The insertion point lies outside the face. Both axes and the definition
    # base point matter. The calibrated orientation increases along +Y.
    model.add_blockref(block.name, (-4, -5), dxfattribs={"rotation": 270, "xscale": -1})
    face = [(0, 0), (8, 0)]
    if annexes:
        face.extend(
            [
                (8, 2),
                (10, 2),
                (10, 5),
                (8, 5),
                (8, 18),
                (13, 18),
                (13, 25),
                (8, 25),
            ]
        )
    face.extend([(8, 30), (8, 30), (0, 30)])
    model.add_lwpolyline(face, close=True, dxfattribs={"layer": "FACES"})
    model.add_text("651", dxfattribs={"layer": "NAMES", "height": 0.4}).set_placement(
        (6, 11)
    )
    for floors, y in zip(levels, (3, 9, 16, 26), strict=True):
        model.add_text(
            f"{floors}F", dxfattribs={"layer": "LEVELS", "height": 0.5}
        ).set_placement((4, y))
    model.add_text("47", dxfattribs={"layer": "NOTES"}).set_placement((3, 5))
    model.add_line((4, 22.03), (12, 22.03), dxfattribs={"layer": "PAVING"})
    model.add_line((9, 3), (9, 4), dxfattribs={"layer": "GRID"})
    if second:
        model.add_blockref(block.name, (20, 6))
        model.add_lwpolyline(
            [(25, 10), (55, 10), (55, 18), (25, 18)],
            close=True,
            dxfattribs={"layer": "FACES"},
        )
        model.add_text(
            "652", dxfattribs={"layer": "NAMES", "height": 0.4}
        ).set_placement((35, 13))
        for x in (33, 43):
            model.add_text(
                "15F", dxfattribs={"layer": "LEVELS", "height": 0.5}
            ).set_placement((x, 14))
    return doc
