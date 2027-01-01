"""Synthetic facade study, derived solely from the independently authored GC-03 fixture."""

from services.backend.tests import gc03_fixture


def study():
    doc = gc03_fixture.study()
    doc.layers.new("BANDS")
    doc.layers.new("UNKNOWN-OPEN")
    block = doc.blocks["Shared bays"]
    doc.modelspace().add_text(
        "3개 층 필 로 티", dxfattribs={"layer": "NOTES"}
    ).set_placement((55, 41))
    doc.layout().add_text("8F PILOTIS", dxfattribs={"layer": "NOTES"}).set_placement(
        (14, 22)
    )
    for i in range(4):
        x = i * 6
        points = [
            (0, 0),
            (6, 0),
            (6, 1),
            (3.4, 1),
            (3.4, 1.2),
            (3.1, 1.2),
            (3.1, 1),
            (0, 1),
        ]
        if i % 2:
            points = [(6 - a, b) for a, b in points]
        block.add_lwpolyline(
            [(x + a, b) for a, b in points], close=True, dxfattribs={"layer": "BANDS"}
        )
        for lo, hi in [(3, 5), (5, 3)]:
            block.add_line(
                (x + 1, lo), (x + 5, hi), dxfattribs={"layer": "UNKNOWN-OPEN"}
            )
    return doc
