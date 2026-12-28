"""Human-readable fixed-version tables shared by CSV and the four Korean PDF templates."""

import csv
import io
import json
import re
from decimal import Decimal
from xml.sax.saxutils import escape


TITLES = {
    "design": "종합 조경 설계 검토",
    "impact": "변경 영향 및 경제성",
    "alternatives": "복수 대안 비교",
    "as_built": "현장 변경 및 준공도서 검토",
}
SECTIONS = {
    "design": [
        "requirements",
        "changes",
        "spatial",
        "quantities",
        "issues",
        "decisions",
        "evidence",
    ],
    "impact": ["changes", "impact", "economics", "schedule", "decisions", "evidence"],
    "alternatives": [
        "alternatives",
        "changes",
        "spatial",
        "quantities",
        "economics",
        "schedule",
        "decisions",
        "evidence",
    ],
    "as_built": ["changes", "field", "as_built", "issues", "decisions", "evidence"],
}
NAMES = {
    "requirements": "확정 요구",
    "changes": "장면 변경",
    "spatial": "공간·환경 검토",
    "quantities": "수량·개략 비용",
    "issues": "공동 검토",
    "decisions": "검토 결정",
    "evidence": "원문 근거",
    "impact": "연관 변경",
    "economics": "경제성",
    "schedule": "공정",
    "alternatives": "대안 비교",
    "field": "현장 변경",
    "as_built": "준공 비교",
}
COLUMNS = [
    "구분",
    "대상·항목",
    "기준·변경 전",
    "결과·변경 후",
    "차이",
    "단위",
    "판정·가정·산식",
    "근거·판본",
]


def show(value):
    if value is None:
        return "미확인"
    if isinstance(value, bool):
        return "예" if value else "아니오"
    if isinstance(value, (int, float, Decimal)):
        return format(Decimal(str(value)).normalize(), "f")
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def report_rows(snap):
    docs = snap["docs"]
    rec = snap["records"]
    groups = {k: [] for k in NAMES}

    def row(group, item, before="", after="", delta="", unit="", note="", source=""):
        groups[group].append(
            (NAMES[group], item, before, after, delta, unit, note, source)
        )

    for req in docs["requirement_set"]["requirements"]:
        values = " · ".join(
            f"{show(v['value'])} {v['unit'] or ''} ({v['state']})"
            for v in req["values"]
        )
        row(
            "requirements",
            req["text"],
            after=values,
            note=req["strength"] + " / " + req["status"],
            source=req["evidence_ids"],
        )
    baseline = docs.get("baseline_scene")
    if baseline:
        left = {e["entity_id"]: e for e in baseline["entities"]}
        right = {e["entity_id"]: e for e in docs["scene"]["entities"]}
        for eid in sorted(left.keys() | right.keys()):
            a, b = left.get(eid), right.get(eid)
            if a == b:
                continue
            name = (b or a)["label"]
            if not a or not b:
                row("changes", name, after="추가" if b else "삭제", source=eid)
                continue
            if a["geometry"] != b["geometry"]:
                from .export_geometry import extent

                row(
                    "changes",
                    name + " · 형상 범위",
                    before=extent([a]),
                    after=extent([b]),
                    unit="m",
                    note="평면 경계 범위 xmin, ymin, xmax, ymax",
                    source=eid,
                )
            aa = {x["key"]: x for x in a["properties"]}
            bb = {x["key"]: x for x in b["properties"]}
            for key in sorted(aa.keys() | bb.keys()):
                if aa.get(key) != bb.get(key):
                    old = aa.get(key, {}).get("value")
                    new = bb.get(key, {}).get("value")
                    delta = (
                        Decimal(str(new)) - Decimal(str(old))
                        if type(old) in (int, float) and type(new) in (int, float)
                        else ""
                    )
                    row(
                        "changes",
                        name + " · " + key,
                        old,
                        new,
                        delta,
                        bb.get(key, {}).get("unit", ""),
                        source=bb.get(key, {}).get("evidence_ids", []),
                    )
    for run in snap["spatial"]:
        r = run["result"]
        for f in r.get("findings", []):
            row(
                "spatial",
                f["message"],
                f.get("threshold_value"),
                f.get("measured_value"),
                f.get("delta"),
                f.get("unit") or "",
                f["outcome"] + " " + ", ".join(f["missing_inputs"]),
                f["evidence_ids"],
            )
        for f in r.get("features", []):
            m = f["metric"]
            row(
                "spatial",
                f["label"],
                after=m["value"],
                unit=m["unit"],
                note=[m["state"], *m.get("missing_inputs", [])],
                source=f["evidence_ids"],
            )
        for q in r.get("rows", []):
            row(
                "quantities",
                q["category"],
                q.get("baseline_quantity"),
                q["quantity"],
                q.get("delta"),
                q["unit"],
                q.get("formula"),
                q["evidence_ids"],
            )
            row(
                "quantities",
                q["category"] + " · 비용",
                after=q.get("subtotal") if q.get("subtotal") is not None else "미산정",
                unit=q.get("currency") or "",
                note=[
                    q.get("price_date"),
                    q.get("price_scope"),
                    q.get("excluded_reason"),
                ],
                source=q.get("price_source"),
            )

    def impact_tables(r, label):
        for change in r["graph"]["changes"]:
            row(
                "changes",
                change.get("field", "부재 변경"),
                change.get("before"),
                change.get("after"),
                unit=change.get("unit"),
                source=change.get("entity_id"),
            )
        for f in r["graph"].get("findings", []):
            row(
                "impact",
                f["target_label"],
                f["expected"],
                f["observed"],
                f["difference"],
                f["unit"],
                [f["status"], f["reason"], f["paths"]],
                f["evidence"],
            )
        econ = r["economics"]
        for key, name in [
            ("normal_change", "정상 설계변경비"),
            ("early", "조기 발견 추가비"),
            ("late", "늦은 발견 추가비"),
            ("potential_avoidance", "가정 기반 잠재 예방 가능액"),
        ]:
            value = econ[key]
            if isinstance(value, dict):
                value = value["total"]
            row(
                "economics",
                label + " · " + name,
                after=Decimal(value) if value is not None else "미산정",
                unit=econ["currency"] or "",
                note=[econ["scope"], econ["assumptions"], econ["omissions"]],
                source=r.get("run_id"),
            )
        for line in econ.get("lines", []):
            row(
                "economics",
                line.get("role", "비용 항목"),
                after=line.get("amount"),
                note=line,
                source=line.get("provenance_id"),
            )
        for k, name in (
            ("added_task_days", "추가 작업 기간"),
            ("finish_delta_days", "전체 종료 변화"),
        ):
            row(
                "schedule",
                label + " · " + name,
                after=r["schedule"][k],
                unit="일",
                note=r["schedule"]["missing_inputs"],
                source=r.get("run_id"),
            )

    for r in rec["impacts"]:
        row(
            "impact",
            "검토한 변경 전후 판본",
            r["pins"]["base_review_context_id"],
            r["pins"]["candidate_review_context_id"],
            note="선택 실행의 기준·후보 비교",
            source=r["run_id"],
        )
        impact_tables(r, "선택 변경")
    if g := rec.get("generation"):
        for a in g["alternatives"]:
            name = a["objective_profile_id"]
            row(
                "alternatives",
                name,
                after=a["constraint_status"],
                note=a["commands"],
                source=a["alternative_id"],
            )
            for m in a["metrics"]:
                row(
                    "alternatives",
                    name + " · " + m["key"],
                    after=m["value"],
                    unit=m["unit"],
                    note=[m["state"], m["missing_inputs"]],
                    source=a["alternative_id"],
                )
            if a["impact"]:
                impact_tables(a["impact"] | {"run_id": a["impact_run_id"]}, name)
        row(
            "alternatives",
            "비교 가중치",
            after=g["comparison"]["weights"],
            note=g["comparison"]["scores"],
            source=g["comparison"]["comparison_id"],
        )
        row(
            "alternatives",
            "보고서에서 선택한 대안",
            after=g["selected_id"] or "선택 보류",
            source=g["comparison"]["comparison_id"],
            note="제품 승인 여부와 사유는 검토 결정에 기록합니다.",
        )
    for f in rec["field_changes"]:
        rev = f["revision"]
        row(
            "field",
            rev["request_text"],
            after=rev["reason"],
            note=[f["decisions"], f["actions"], f["application"]],
            source=rev["revision_id"],
        )
    for r in rec["as_built"]:
        for f in r["findings"]:
            row(
                "as_built",
                f["field"],
                f["expected"],
                f["observed"],
                f["delta"],
                f["unit"],
                [f["status"], f["reason"], r["run_id"], r["pins"]["mapping_id"]],
                [f["design_evidence"], f["asbuilt_evidence"]],
            )
        for note in r["notes"]:
            row("as_built", "담당자 처리", after=note, source=r["run_id"])
    for item in snap["issues"]:
        i = item["issue"]
        row(
            "issues",
            i["title"],
            after=i["status"],
            note=[
                i["description"],
                i["assignee_user_id"],
                i.get("due_on"),
                i["resolution_reason"],
            ],
            source=i["issue_id"],
        )
        for c in item["comments"]:
            row(
                "issues",
                c["author_user_id"],
                after=c["body"],
                note=c["created_at"],
                source=c["comment_id"],
            )
    for a in rec["approvals"]:
        row(
            "decisions",
            a["decision"],
            after=a["reason"],
            note=[a["actor_user_id"], a["created_at"], a.get("conditions", [])],
            source=a["approval_id"],
        )
    for a in rec["receipts"]:
        row(
            "decisions",
            "장면 Apply",
            after=a["scene_revision_id"],
            note=a["review_context_id"],
            source=a["receipt_id"],
        )
    for a in snap["evidence"]:
        row(
            "evidence",
            a["evidence_id"],
            after=a.get("quote") or a.get("locator"),
            note=a.get("location", a.get("locator")),
            source=a["source_version_id"],
        )
    selected = snap["include_sections"] or SECTIONS[snap["report_type"]]
    for key in selected:
        yield from (
            groups[key]
            or [
                (
                    NAMES[key],
                    "검토 입력",
                    "",
                    "미산정" if key in ("economics", "schedule") else "자료 없음",
                    "",
                    "",
                    "이 판본에 연결된 항목 없음",
                    "",
                )
            ]
        )


def csv_file(snap):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(COLUMNS)
    for row in report_rows(snap):
        cells = []
        for v in row:
            value = show(v)
            if (
                not isinstance(v, (float, int, Decimal))
                and not re.fullmatch(r"-?\d+(\.\d+)?", value)
                and (
                    value.lstrip().startswith(("=", "+", "-", "@"))
                    or value.startswith(("\r", "\n", "\t"))
                )
            ):
                value = "'" + value
            cells.append(value)
        writer.writerow(cells)
    return output.getvalue().encode("utf-8-sig")


def _register_font():
    import os
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    font = (
        os.path.join(os.environ["WINDIR"], "Fonts", "NanumGothic.ttf")
        if os.name == "nt"
        else "/usr/share/fonts/truetype/nanum/NanumGothic.ttf"
    )
    pdfmetrics.registerFont(TTFont("StudioKorean", font))


def pdf_file(snap):
    _register_font()
    if "inspection_report" in snap or "tree_report" in snap:
        from .inspection_pdf import pdf

        return pdf(snap)

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import (
        SimpleDocTemplate,
        Paragraph,
        Spacer,
        Table,
        TableStyle,
    )
    from reportlab.graphics.shapes import Drawing, PolyLine, Circle
    from .export_geometry import entities, chains, extent

    title = TITLES[snap["report_type"]] + " 보고서"
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        title=title,
        author="GroundCheck Studio",
        leftMargin=36,
        rightMargin=36,
        topMargin=42,
        bottomMargin=42,
    )

    def para(value, size=9, color="#243b39"):
        return Paragraph(
            escape(show(value)).replace("\n", "<br/>"),
            ParagraphStyle(
                "ko",
                fontName="StudioKorean",
                fontSize=size,
                leading=size * 1.55,
                wordWrap="CJK",
                textColor=colors.HexColor(color),
                spaceAfter=3,
            ),
        )

    content = [
        para(snap["project_name"], 11),
        para(title, 21),
        para("검토 판본 " + snap["context"]["review_context_id"]),
        para(
            "장면 "
            + snap["context"]["scene_revision_id"]
            + "  ·  "
            + snap["created_at"]
        ),
        para(
            "합성 시험 자료"
            if snap["docs"]["scene"]["synthetic"]
            else "사용자 제공 자료 · 제품 내 검토"
        ),
        Spacer(1, 9),
    ]
    if business := snap.get("business_basis"):
        content.append(
            para(
                "업무 기준 "
                + business["impact_basis_version_id"]
                + " · "
                + business["scope"]
            )
        )
    if baseline := snap["docs"].get("baseline_context"):
        content.append(para("비교 기준 장면 " + baseline["scene_revision_id"]))
    items = entities(snap)
    if items:
        x0, y0, x1, y1 = extent(items)
        scale = min(484 / max(1, x1 - x0), 165 / max(1, y1 - y0))
        draw = Drawing(510, 185)
        for e in items:
            for chain in chains(e):
                pts = [
                    v
                    for p in chain
                    for v in (10 + (p[0] - x0) * scale, 8 + (p[1] - y0) * scale)
                ]
                if len(pts) == 2:
                    draw.add(
                        Circle(
                            *pts,
                            1.55,
                            strokeWidth=0,
                            fillColor=colors.HexColor("#367459"),
                        )
                    )
                elif pts:
                    draw.add(
                        PolyLine(
                            pts,
                            strokeColor=colors.HexColor("#537075"),
                            strokeWidth=0.55,
                        )
                    )
        content.extend(
            [draw, para("선택 레이어의 평면 배치 · 좌표 단위 m", 8), Spacer(1, 7)]
        )
    group = None
    for section, item, before, after, delta, unit, note, source in report_rows(snap):
        if group != section:
            content.extend([Spacer(1, 8), para(section, 14, "#164f45")])
            group = section
        content.append(para(item, 10))
        numbers = [
            (k, v)
            for k, v in (
                ("기준", before),
                ("결과", after),
                ("차이", delta),
                ("단위", unit),
            )
            if v != ""
        ]
        if numbers and all(len(show(v)) < 70 for _, v in numbers):
            cell_width = min(170, (doc.width - 14) / len(numbers))
            table = Table(
                [[para(k, 8) for k, _ in numbers], [para(v, 9) for _, v in numbers]],
                colWidths=[cell_width] * len(numbers),
                hAlign="LEFT",
            )
            table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e7f0ec")),
                        ("BOX", (0, 0), (-1, -1), 0.35, colors.HexColor("#bccfc6")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ]
                )
            )
            content.append(table)
            numbers = []
        # Long evidence paths can flow across pages independently of the numeric table.
        for label, v in [*numbers, ("판정·산식", note), ("근거", source)]:
            if v not in ("", [], {}):
                content.append(para(label + "  " + show(v), 8))

    def footer(canvas, doc):
        canvas.setFont("StudioKorean", 8)
        canvas.drawString(36, 22, "GroundCheck Studio   |   고정 판본 · 기획 검토")
        canvas.drawRightString(A4[0] - 36, 22, str(doc.page))

    doc.build(content, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
