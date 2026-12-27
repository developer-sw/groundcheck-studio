"""Create an independent multi-height study for local Studio tests."""

import argparse
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".dxf":
        parser.error("Choose a new DXF output file.")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from services.backend.tests.gc05_fixture import study

    drawing = study()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8", newline="\n") as out:
        drawing.write(out)


if __name__ == "__main__":
    main()
