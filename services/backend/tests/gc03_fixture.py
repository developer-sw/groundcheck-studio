"""An independently drawn stepped courtyard study. All dimensions here are metres."""

import ezdxf
from ezdxf.enums import TextEntityAlignment

OUTLINE = [(0, 0), (24, 0), (24, 8), (22, 8), (22, 10), (15, 10), (15, 8), (0, 8)]
LAYERS = ("FACES", "LEVELS", "NAMES", "NOTES")


def drawing(*, broken=False, nested=False):
    doc = ezdxf.new("R2013", units=ezdxf.units.M)
    for layer in LAYERS:
        doc.layers.new(layer)
    block = doc.blocks.new("Shared bays", base_point=(2, 1))
    block.add_lwpolyline(OUTLINE, close=True)
    # Each neighboring pair shares a run. None of the lines assert a height.
    for x, y0, y1 in (
        (6, 0, 8),
        (12, -0.001, 3),
        (12, 4 if broken else 3, 7.998),
        (18, -0.002, 4),
    ):
        for side in (-1, 1):
            block.add_lwpolyline([(x + side, y0), (x, y0), (x, y1), (x + side, y1)])
    # Two identical hatch edges must not turn into a longer competing cut.
    for _ in range(2):
        block.add_hatch().paths.add_polyline_path(
            [(16, 0), (17, 0), (17, 12), (16, 12)]
        )
    if nested:
        wrapper = doc.blocks.new("Bays in frame", base_point=(4, 5))
        wrapper.add_blockref(
            block.name, (4, 5), dxfattribs={"rotation": 90, "xscale": -2}
        )
    return doc


def place(
    doc, number, xy, *, rotation=0, sx=1, sy=1, levels=(14, 14, 11, 8), nested=False
):
    model = doc.modelspace()
    parent = doc.blocks["Bays in frame" if nested else "Shared bays"]
    insert = model.add_blockref(
        parent.name, xy, dxfattribs={"rotation": rotation, "xscale": sx, "yscale": sy}
    )
    transform = insert.matrix44()
    if nested:
        transform = next(iter(parent)).matrix44() @ transform

    def point(x, y):
        q = transform.transform((x, y))
        return q.x, q.y

    face = model.add_lwpolyline(
        [point(*p) for p in OUTLINE], close=True, dxfattribs={"layer": "FACES"}
    )
    model.add_text(
        str(number), dxfattribs={"layer": "NAMES", "height": 0.55}
    ).set_placement(point(3, 6), align=TextEntityAlignment.MIDDLE_CENTER)
    for x, floors in zip((3, 9, 15, 21), levels, strict=True):
        model.add_text(
            f"{floors}F", dxfattribs={"layer": "LEVELS", "height": 0.45}
        ).set_placement(point(x, 2), align=TextEntityAlignment.RIGHT)
    model.add_text("80", dxfattribs={"layer": "NOTES", "height": 0.35}).set_placement(
        point(1, 1)
    )
    doc.layout().add_text("30F", dxfattribs={"layer": "LEVELS"}).set_placement(
        point(6, 5)
    )
    return face.dxf.handle, insert.dxf.handle


def study():
    doc = drawing()
    place(doc, 731, (12, 21))
    place(doc, 732, (58, 45), rotation=90, sx=-0.9, sy=1.2, levels=(9,) * 4)
    return doc
