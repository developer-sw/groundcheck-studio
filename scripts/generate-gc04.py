"""Create a rotated, multi-height DXF with two hypothetical annexes."""

import argparse
from pathlib import Path
from runpy import run_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".dxf":
        parser.error("Choose a new DXF output file.")
    fixture = (
        Path(__file__).resolve().parents[1] / "services/backend/tests/gc04_fixture.py"
    )
    drawing = run_path(str(fixture))["drawing"]()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8", newline="\n") as out:
        drawing.write(out)


if __name__ == "__main__":
    main()
