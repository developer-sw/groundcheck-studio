"""Regenerate the two authored AT-47 input sets in a development checkout.

Run inside the backend image (reportlab, ezdxf and NanumGothic installed).
The separately authored scoring key is intentionally not generated here.
"""

from pathlib import Path
from hashlib import sha256
import csv
import json
import ezdxf
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parent
pdfmetrics.registerFont(
    TTFont("Nanum", "/usr/share/fonts/truetype/nanum/NanumGothic.ttf")
)
# Different numbers and identifiers, identical document structure and task load.
SETS = [
    ("east", "동측 정원", 40, 1.5, 1.8, 18, 10, 1.2, 1.8, 8, 7, 2, 12000),
    ("west", "서측 정원", 50, 1.6, 2.0, 16, 9, 1.4, 1.9, 7, 6, 3, 14000),
]


def write_drawing(path, length, width, count, bench_x):
    doc = ezdxf.new("R2013", units=6)
    doc.header["$DIMSTYLE"] = "Standard"
    m = doc.modelspace()
    for layer in ("PATH", "TREE", "BENCH"):
        doc.layers.add(layer)
    m.add_lwpolyline(
        [(0, 0), (length, 0), (length, width), (0, width)],
        close=True,
        dxfattribs={"layer": "PATH"},
    )
    for idx in range(count):
        m.add_point((4 * idx, 6), dxfattribs={"layer": "TREE"})
    m.add_point((bench_x, 3), dxfattribs={"layer": "BENCH"})
    doc.saveas(path)


for (
    variant,
    title,
    length,
    old,
    new,
    trunk_before,
    trunk_after,
    support,
    ordered,
    trees,
    counted,
    shift,
    price,
) in SETS:
    folder = ROOT / variant
    folder.mkdir(exist_ok=True)
    c = Canvas(str(folder / "brief.pdf"), pagesize=(595, 842), invariant=True)
    c.setTitle(f"{title} 개정 설계 지시서")
    c.setAuthor("GroundCheck Studio")
    c.setFillColor(HexColor("#143e35"))
    c.rect(0, 705, 595, 137, fill=1, stroke=0)
    c.setFillColor(HexColor("#ffffff"))
    c.setFont("Nanum", 11)
    c.drawString(42, 795, "GroundCheck Studio   /   합성 시험 자료")
    c.setFont("Nanum", 23)
    c.drawString(42, 745, f"{title} 개정 설계 지시서")
    c.setFillColor(HexColor("#243a32"))
    lines = [
        ("R1  이전 보행로", f"주 출입구 보행로의 이전 설계 폭은 {old} m이다."),
        ("R2  승인 개정", f"같은 보행로의 승인 폭은 {new} m이다."),
        (
            "R3  수목 규격",
            f"T-01 근원직경을 {trunk_before} cm에서 {trunk_after} cm로 변경한다.",
        ),
        (
            "R4  연관 지주대",
            f"T-01에 연결된 S-01 지주대의 승인 높이는 {support} m이다.",
        ),
        ("R5  유지 지주대", "S-02는 변경하지 않는다. 승인 높이는 1.6 m이다."),
        ("R6  관로", "관로 깊이를 확인할 수 있는 조사 기록은 미제공이다."),
    ]
    for i, (heading, body) in enumerate(lines):
        y = 650 - i * 85
        c.setFont("Nanum", 14)
        c.drawString(42, y, heading)
        c.setFont("Nanum", 11)
        c.drawString(42, y - 26, body)
    c.setFont("Nanum", 10)
    c.drawString(
        42, 61, "설계 상태는 승인 도면, 시공 기록은 준공 도면과 각각 대조한다."
    )
    c.drawRightString(550, 61, "1 / 1")
    c.save()
    write_drawing(folder / "plan.dxf", length, new, trees, 14)
    write_drawing(folder / "asbuilt.dxf", length, old, counted, 14 - shift)
    with (folder / "ledger.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerows(
            [
                ("item", "amount", "unit", "scope"),
                ("S-01", ordered, "m", "발주 높이"),
                ("S-02", 1.6, "m", "발주 높이"),
                ("PAVE", price, "KRW/m2", "합성 포장 증감분 재료비 · 세금·노무 제외"),
            ]
        )
    files = {
        n: sha256((folder / n).read_bytes()).hexdigest()
        for n in ("brief.pdf", "plan.dxf", "asbuilt.dxf", "ledger.csv")
    }
    (folder / "manifest.json").write_text(
        json.dumps(
            {"dataset": variant, "label": title, "files": files},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
