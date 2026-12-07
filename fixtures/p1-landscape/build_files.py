"""Regenerate the authored PDFs or DXFs explicitly. Production imports use the checked-in bytes."""

import argparse
from pathlib import Path

ROOT = Path(__file__).parent
SHEETS = {
    "requirements-draft": (
        "수목 규격 변경 요구서",
        "초안 D1",
        [
            "T-A 느티나무의 근원직경은 20cm로 계획한다.",
            "대표 수목의 식재 위치는 식재도면 T-A 표기를 따른다.",
            "T-B는 이름이 같아도 별도 객체다. 적용 대상은 T-A 한 주다.",
        ],
    ),
    "requirements-approved": (
        "수목 규격 변경 요구서",
        "프로젝트 승인안 R2",
        [
            "T-A 느티나무의 근원직경을 8cm로 변경한다.",
            "S-A 지주대의 승인 높이는 1.2m이다.",
            "흉고직경은 미확인이다. 근원직경과 별도로 기록한다.",
            "이 조건은 합성 프로젝트 A 식재구역의 T-A와 S-A에만 적용한다.",
        ],
    ),
    "support-spec": (
        "지주대 규격 명세",
        "상세도 SD-01 · 개정 2",
        [
            "S-A는 T-A와 연결된 삼각 지주대이며 높이는 1.2m이다.",
            "S-B는 T-B에 연결된 별도 지주대로, 승인·발주 높이 모두 1.8m이다.",
            "S-X 지주대는 원문 규격과 단가가 미확인이다.",
            "시공 전 시험 입력이며 실제 발주나 현장 측량에 사용할 수 없다.",
        ],
    ),
}


def pdfs(font_path):
    from reportlab.lib.colors import HexColor
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas

    pdfmetrics.registerFont(TTFont("Nanum", font_path))
    for slug, (title, edition, lines) in SHEETS.items():
        c = Canvas(str(ROOT / (slug + ".pdf")), pagesize=(595, 842), invariant=True)
        c.setTitle(title)
        c.setAuthor("GroundCheck Studio")
        c.setFillColor(HexColor("#245046"))
        c.rect(0, 700, 595, 142, fill=1, stroke=0)
        c.setFillColor(HexColor("#ffffff"))
        c.setFont("Nanum", 11)
        c.drawString(44, 794, "GroundCheck Studio  /  조경 변경 검토")
        c.setFont("Nanum", 23)
        c.drawString(44, 741, title)
        c.setFillColor(HexColor("#24322e"))
        c.setFont("Nanum", 14)
        c.drawString(44, 654, edition)
        c.setFont("Nanum", 11)
        for n, line in enumerate(lines):
            c.drawString(44, 598 - n * 38, line)
        c.setFont("Nanum", 10)
        c.drawString(44, 68, "자체 제작 합성 자료 · 현장 원본 및 법정 규격 아님")
        c.drawRightString(550, 68, "1 / 1")
        c.showPage()
        c.save()


def drawings():
    import ezdxf

    ezdxf.options.write_fixed_meta_data_for_testing = True
    for slug in ["planting-plan", "support-detail", "as-built"]:
        doc = ezdxf.new("R2010", units=6)
        m = doc.modelspace()
        for name in ["TREE", "SUPPORT", "BED", "PAVING", "UTILITY", "FACILITY", "NOTES"]:
            doc.layers.add(name)

        def label(text, x, y):
            m.add_text(text, dxfattribs={"height": 0.32, "layer": "NOTES", "insert": (x, y)})

        if slug == "support-detail":
            m.add_line((0, 0), (0, 1.2), dxfattribs={"layer": "SUPPORT"})
            label("SD-01 / S-A height 1.2 m", 0.3, 0.6)
        else:
            for ident, layer, x, y in [
                ("T-A", "TREE", 3, 3),
                ("T-B", "TREE", 9, 3),
                ("T-X", "TREE", 15, 3),
                ("S-A", "SUPPORT", 3.5, 3),
                ("S-B", "SUPPORT", 9.5, 3),
                ("S-X", "SUPPORT", 15.5, 3),
                ("F-1", "FACILITY", 7, 8),
            ]:
                if slug == "as-built" and ident == "S-X":
                    continue
                m.add_point((x, y), dxfattribs={"layer": layer})
                label(ident, x, y + (0.45 if layer == "TREE" else -0.55))
            for layer, coords in [
                ("BED", [(0, 1), (18, 1), (18, 6), (0, 6)]),
                ("PAVING", [(0, 9), (18, 9), (18, 11), (0, 11)]),
            ]:
                m.add_lwpolyline(coords, close=True, dxfattribs={"layer": layer})
            m.add_line((0, 13), (18, 13), dxfattribs={"layer": "UTILITY"})
            label("S-A reported 1.8 m" if slug == "as-built" else "S-A approved 1.2 m", 0, 17)
        label("GroundCheck / SYNTHETIC / metres", 0, 20)
        with (ROOT / (slug + ".dxf")).open("w", encoding="utf8", newline="\n") as out:
            doc.write(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("format", choices=["pdf", "dxf"])
    parser.add_argument("--font", help="Path to the NanumGothic TTF (SIL OFL)")
    args = parser.parse_args()
    if args.format == "pdf":
        if not args.font:
            parser.error("PDF generation requires --font")
        pdfs(args.font)
    else:
        drawings()
