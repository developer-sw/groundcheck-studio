"""Author a synthetic apartment study with two rows of rectangular buildings."""

import argparse
from pathlib import Path

import ezdxf


def drawing():
    doc = ezdxf.new("R2013", units=ezdxf.units.MM)
    for name in ("FACES", "NAMES", "LEVELS", "NOTES"):
        doc.layers.new(name)
    model = doc.modelspace()
    for i in range(8):
        x = 3120000 + 21000 * (i % 4)
        y = 740000 + 18000 * (i // 4)
        points = [(x, y), (x + 14000, y), (x + 14000, y + 10000), (x, y + 10000)]
        if i == 1:
            points[1:1] = [points[1]] * 3
        if i == 3:
            points.append((x, y + 0.035))
        model.add_lwpolyline(points, close=i != 3, dxfattribs={"layer": "FACES"})

        def mark(text, layer, dx, dy, *, x=x, y=y):
            model.add_text(text, dxfattribs={"layer": layer, "height": 680}).set_placement(
                (x + dx, y + dy)
            )

        mark(str(861 + i), "NAMES", 6100, 6600)
        mark(f"{11 + i}F", "LEVELS", 3600, 3500)
        mark(f"{11 + i if i < 4 else 20 + i}F", "LEVELS", 8800, 3500)
        mark("80", "NOTES", 500, 600)
    return doc


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".dxf":
        parser.error("Choose a new DXF output file.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8", newline="\n") as out:
        drawing().write(out)
