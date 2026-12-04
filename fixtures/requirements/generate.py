"""Build two synthetic Korean review sheets from independently authored metre coordinates."""

from io import StringIO
from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment


def main():
    ezdxf.options.write_fixed_meta_data_for_testing = True
    folder = Path(__file__).parent
    for revision, width in [
        ("draft", "주 출입구에서 놀이터까지 보행로 폭 1.5m 이상"),
        ("revised", "주 출입구에서 놀이터까지 보행로 폭은 같은 구간 1.8m 이상"),
    ]:
        doc = ezdxf.new("R2010", units=6)
        drawing = doc.modelspace()
        doc.layers.add("REQUIREMENTS")
        for caption, location in [
            (width, (53, 27)),
            ("기존 수목 8개 유지", (49, 21)),
            ("관로 깊이 미상", (32, 14)),
        ]:
            text = drawing.add_text(caption, dxfattribs={"layer": "REQUIREMENTS", "height": 0.4})
            text.set_placement(location, align=TextEntityAlignment.RIGHT)
            text.dxf.insert = (0, 0)
        out = StringIO()
        doc.write(out)
        (folder / f"brief-{revision}.dxf").write_bytes(out.getvalue().encode("utf8"))


if __name__ == "__main__":
    main()
