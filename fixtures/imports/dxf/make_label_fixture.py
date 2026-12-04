"""Create the synthetic DXF TEXT alignment regression sheet. All coordinates are authored in metres."""

from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment


def label(layout, caption, alignment, first, second, **attributes):
    text = layout.add_text(caption, dxfattribs={"height": 0.4, "insert": first, **attributes})
    text.set_align_enum(alignment)
    text.dxf.align_point = second


if __name__ == "__main__":
    doc = ezdxf.new("R2010", units=6)
    space = doc.modelspace()
    label(space, "보행 폭 2m", TextEntityAlignment.RIGHT, (0, 0), (53, 27))
    label(space, "LEFT", TextEntityAlignment.LEFT, (1, 2), (84, 90))
    label(space, "CENTER", TextEntityAlignment.CENTER, (0, 0), (47, 31))
    label(space, "OCS RIGHT", TextEntityAlignment.RIGHT, (0, 0), (5, 9), extrusion=(0, 0, -1))

    block = doc.blocks.new("LABELS", base_point=(1, 1))
    label(block, "BLOCK CENTER", TextEntityAlignment.MIDDLE_CENTER, (0, 0), (4, 3))
    label(block, "BLOCK FIT", TextEntityAlignment.FIT, (2, 2), (6, 2))
    label(block, "BLOCK ALIGNED", TextEntityAlignment.ALIGNED, (1, 1), (1, 5))
    space.add_blockref("LABELS", (20, 10), dxfattribs={"rotation": 90, "xscale": 2, "yscale": 3})
    doc.saveas(Path(__file__).with_name("text-alignment-m.dxf"))
