"""Generate an original, metre-based apartment review drawing for local UI tests."""

import argparse
from pathlib import Path

import ezdxf


def drawing():
    doc = ezdxf.new("R2013", units=ezdxf.units.M)
    doc.layers.new("REVIEW_OUTLINE")
    doc.layers.new("REVIEW_TEXT")
    doc.layers.new("REVIEW_LEVEL")
    doc.layers.new("DIMENSION_NOTES")
    model = doc.modelspace()
    text = {"layer": "REVIEW_TEXT", "height": 0.6}
    for x, number, floors, closed in [
        (10, "731", ["24F", "24F"], True),
        (30, "732", ["13F"], False),
        (50, "733", ["9F", "18F"], True),
        (70, "734", [], True),
    ]:
        model.add_lwpolyline(
            [(x, 20), (x + 12, 20), (x + 12, 28), (x, 28)],
            close=closed,
            dxfattribs={"layer": "REVIEW_OUTLINE"},
        )
        model.add_text(number, dxfattribs=text).set_placement((x + 5, 26))
        for index, value in enumerate(floors):
            model.add_text(value, dxfattribs={**text, "layer": "REVIEW_LEVEL"}).set_placement(
                (x + 5, 24 - 2 * index)
            )
    # Only a reviewer can separate the unrelated dimension from a building number.
    model.add_text("900", dxfattribs={"layer": "DIMENSION_NOTES"}).set_placement((11, 22))
    # Same XY in paper space must never supply or override a model-space floor.
    doc.layout().add_text("4F", dxfattribs=text).set_placement((16, 24))
    return doc


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".dxf":
        parser.error("Choose a new .dxf file.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8", newline="\n") as stream:
        drawing().write(stream)
