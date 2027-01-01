"""Printable decision sheets. Receives only data from a fixed report."""

import io
from decimal import Decimal
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import (
    CondPageBreak,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .export_reports import show

INK = "#152F34"
TEAL = "#006454"
PALE = "#EBF4F1"
MUTED = "#495F65"
RUST = "#A33A18"
FONT = "StudioKorean"
STATES = {
    "match": "일치",
    "mismatch": "불일치",
    "unknown": "미확인",
    "conflict": "충돌 · 보류",
}
ACTIONS = {
    "approve": "승인",
    "hold": "보류",
    "reject": "반려",
    "discard": "폐기",
    "apply": "채택",
}
ROLES = {
    "approval": "승인 기준",
    "order": "발주",
    "quantity": "준공 수량표",
    "drawing": "준공도",
}


def _p(value, size=9, color=INK, *, right=False):
    return Paragraph(
        escape(show(value)).replace("\n", "<br/>"),
        ParagraphStyle(
            "body",
            fontName=FONT,
            fontSize=size,
            leading=size * 1.48,
            wordWrap="CJK",
            textColor=HexColor(color),
            alignment=2 if right else 0,
        ),
    )


def _heading(label):
    return [Spacer(1, 12), _p(label, 13, TEAL), Spacer(1, 5)]


def _grid(labels, widths, body, numeric=()):
    header = [_p(v, 8, "#FFFFFF", right=i in numeric) for i, v in enumerate(labels)]
    cells = [
        [
            v if isinstance(v, Paragraph) else _p(v, right=i in numeric)
            for i, v in enumerate(row)
        ]
        for row in body
    ]
    return Table(
        [header, *cells],
        colWidths=widths,
        repeatRows=1,
        hAlign="LEFT",
        style=TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HexColor(TEAL)),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, -1),
                    [HexColor(PALE), HexColor("#F7F9F9")],
                ),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
            ]
        ),
    )


def _signed(mm):
    if mm is None:
        return "미확인"
    value = Decimal(mm)
    return ("+" if value > 0 else "") + (format(value, "f") if value else "0")


def _finding(item, key):
    v = item[key]
    if key == "approval":
        return "기준" if v["mm"] is not None else "미확인"
    if key == "order":
        return STATES[item["order_state"]]
    if v["delta_mm"] is None:
        return "미확인"
    return "불일치" if Decimal(v["delta_mm"]) else "일치"


def _measurement(item, key):
    v = item[key]
    status = _finding(item, key)
    color = TEAL if status in ("일치", "기준") else RUST
    raw = f"{v['raw']} {v['unit'] or '(단위 미확인)'}" if v["raw"] else "미확인"
    # Unparseable entries may contain long free text. Preserve the entire
    # quote below, outside the numeric grid, so it can flow across pages.
    return [
        ROLES[key],
        raw if len(raw) < 42 else "원문 참조",
        v["mm"],
        _p("-" if key == "approval" else _signed(v["delta_mm"]), 10, color, right=True),
        _p(status, 9, color),
    ]


def _inspect(report):
    run = report["run"]
    yield _p(
        "높이 차이는 각 자료의 높이에서 승인 높이를 뺀 값입니다. 양수면 승인보다 높습니다.",
        10,
    )
    yield _p(
        "설계 적용과 발주·준공 판단은 별개입니다. 한 항목의 일치만으로 전체 준공을 승인할 수 없습니다.",
        9,
        MUTED,
    )
    for item in run["items"]:
        label = f"{item['label']}  ·  {item['entity_id']}"
        if item["tree_id"]:
            label += "    /    연결 수목 " + item["tree_id"]
        group = [
            *_heading(label),
            _grid(
                ["자료", "원문 값", "환산 (mm)", "승인 대비 (mm)", "판정"],
                [96, 109, 95, 115, 85],
                [_measurement(item, key) for key in ROLES],
                (1, 2, 3),
            ),
            Spacer(1, 5),
            _p(
                f"발주 {STATES[item['order_state']]}     /     준공 자료 종합 {STATES[item['ab_state']]}",
                10,
            ),
        ]
        for key, caption in ROLES.items():
            if reason := item[key]["reason"]:
                group.append(_p(f"{caption}  ·  {reason}", 9, RUST))
        decisions = [
            d for d in report["decisions"] if d["entity_id"] == item["entity_id"]
        ]
        if not decisions:
            group.append(_p("이 실행에 포함된 이슈 결정 없음", 9, MUTED))
        for d in decisions:
            task = "발주" if d["scope"] == "order" else "준공"
            group.append(
                _p(
                    f"{task} {ACTIONS[d['action']]}  ·  {d['actor']}  ·  {d['created_at']}",
                    9,
                    TEAL,
                )
            )
            group.append(_p(d["reason"]))
        yield KeepTogether(group)
    if impact := report.get("impact"):
        econ = impact["economics"]

        def amount(key):
            value = econ[key]
            if isinstance(value, dict):
                value = value["total"]
            return f"{Decimal(value):,f}" if value is not None else "미산정"

        yield KeepTogether(
            [
                *_heading(
                    "설계 적용 당시의 비용 가정  ·  "
                    + (econ["currency"] or "통화 미확인")
                ),
                _grid(
                    ["정상 설계변경비", "지연 추가비", "조기 추가비", "잠재 회피비용"],
                    [125] * 4,
                    [
                        [
                            amount(k)
                            for k in (
                                "normal_change",
                                "late",
                                "early",
                                "potential_avoidance",
                            )
                        ]
                    ],
                    (0, 1, 2, 3),
                ),
                Spacer(1, 5),
                _p(
                    "같은 설계 변경을 한 번만 산정한 가정입니다. 문서 정정 후 적용 여부는 재검토가 필요하며 실적을 뜻하지 않습니다.",
                    9,
                    MUTED,
                ),
            ]
        )
    yield CondPageBreak(260)
    yield Spacer(1, 11)
    yield _p("자료별 원문 대조", 18)
    for item in run["items"]:
        group = _heading(f"{item['label']}  ·  {item['entity_id']}")
        refs = [(name, item[k]) for k, name in ROLES.items()]
        if item["relation"]:
            refs.append(("연결 근거", item["relation"]))
        refs.extend(("참고 근거", v) for v in item["references"])
        for role, v in refs:
            locators = [
                v["name"],
                f"{v['page']}쪽" if v["page"] else "",
                v["row_key"],
                v["column"],
                v["locator"],
            ]
            source = "  ·  ".join(dict.fromkeys(part for part in locators if part))
            group.extend(
                [
                    _p(f"{role}    /    {source}", 9, TEAL),
                    _p(v["quote"] or v["reason"] or "인용문 미확인"),
                    _p(
                        f"원본 {v['source_version_id']}    /    근거 {v['evidence_id'] or '미확인'}",
                        8,
                        MUTED,
                    ),
                    Spacer(1, 7),
                ]
            )
        yield KeepTogether(group)


def _centre_mm(x):
    if x is None:
        return "판독 보류"
    if x == 0:
        return "0.000 / 접촉"
    mm = x * 1000
    side = "안" if x < 0 else "밖"
    number = f"{mm:+.3f}" if abs(mm) >= 0.001 else f"{mm:+.3g}"
    return f"{number} / {side}"


def _boundary_rows(review):
    # Only print diagnostics frozen with this decision. Never infer them
    # from today's layers, even for an identical drawing and displacement.
    for key, name in (("before", "시작"), ("after", "후보")):
        for plot in review["comparison"][key]["plots"]:
            check = plot.get("boundary_review") or {}
            if not (detail := check.get("detail")):
                continue
            label = {
                "different": "경계 판정 다름",
                "consistent": "안팎 일치",
                "indeterminate": "판정 보류",
            }[detail["relation"]]
            yield [
                name,
                f"{plot['drawing']}/{plot['path']}",
                _centre_mm(check["source_distance_m"]),
                _centre_mm(plot["distance_m"]),
                label + ("\n" + detail["reason"] if detail["reason"] else ""),
            ]


def _tree(report):
    tree = report["tree"]
    impact = report["impact"]
    original = tree.get("source_xy", tree["xy"])
    yield _p(f"{tree['species']}    /    {tree['spec'] or '규격 미확인'}", 14, TEAL)
    yield _p(f"교목 원문 배치 경로    {tree['path']}    /    기호 {tree['block']}")
    yield from _heading("설계 위치  ·  프로젝트 평면 좌표")
    yield _grid(
        ["축", "원안 (m)", "저장 위치 (m)", "원안 대비 (m)"],
        [53, 149, 149, 149],
        [
            [axis, f"{a:.8f}", f"{b:.8f}", f"{b - a:+.8f}"]
            for axis, a, b in zip("XY", original, tree["xy"], strict=True)
        ],
        (1, 2, 3),
    )
    yield Spacer(1, 7)
    yield _p(
        "원안과 위치가 달라 이격·식재 경계·통행 여건·일조를 다시 검토해야 합니다."
        if original != tree["xy"]
        else "원문과 저장 위치가 같습니다."
    )
    yield from _heading("원문 규격  ·  이동 전후 공통")
    yield _p(
        f"수고 H (m)    {show(tree['height_m'])}      /      수관폭 W (m)    {show(tree['width_m'])}",
        11,
    )
    yield _p(
        "W는 수관폭입니다. 규격이나 수종이 같아도 개별 발주 행이나 지주 높이를 특정할 수 없습니다.",
        9,
        MUTED,
    )
    yield from _heading("이 교목의 위치 검토로 발생한 업무 기록")
    yield _grid(
        ["규격 변경", "신규 발주", "발주 수정", "근거 없는 준공 확정"],
        [109, 109, 109, 173],
        [
            [
                f"{impact[key]}건"
                for key in (
                    "spec_changes",
                    "new_orders",
                    "order_edits",
                    "completion_claims",
                )
            ]
        ],
        (0, 1, 2, 3),
    )
    yield Spacer(1, 7)
    yield _p("추가비 미산정", 11, RUST)
    yield _p(impact["reason"])
    yield from _heading("검토 이력  ·  원문 도면 축 기준")
    if not report["ledger"]:
        yield _p("이 원문과 장면에 포함된 위치 결정 없음", 9, MUTED)
    for row in report["ledger"]:
        d = row["decision"]
        move = d["review"]["move"]
        dx, dy = move["delta_m"]
        yield KeepTogether(
            [
                _p(
                    f"{ACTIONS[d['action']]}    {move['label']}    /    X {dx:+g} m    Y {dy:+g} m    /    {d['actor']}    {d['created_at']}",
                    9,
                    TEAL,
                ),
                _p(d["reason"]),
                Spacer(1, 4),
            ]
        )
        if evidence := list(_boundary_rows(d["review"])):
            yield CondPageBreak(78)
            yield _p(
                f"교목 중심 경계 비교 · 검토 {move['base_review_context_id']}", 8, TEAL
            )
            yield _p(
                "수관 면적과 별개입니다. 채택 다각형이 설계 검토의 기준입니다.",
                8,
                MUTED,
            )
            yield _grid(
                ["위치", "경계", "원문 mm", "채택 mm", "판정과 검토 사유"],
                [38, 92, 86, 86, 198],
                evidence,
            )


def _trace(report):
    yield "report", report["report_id"]
    yield "project", report["project_id"]
    yield "branch", report["branch_id"]
    yield "scene", report["scene_revision_id"]
    yield "context", report["review_context_id"]
    yield "payload_sha256", report["payload_sha256"]
    if run := report.get("run"):
        yield "design_receipt", run["design_receipt"]["receipt_id"]
        yield "run", run["run_id"]
        yield "prior_run", run["prior_run_id"]
        yield "impact_run", run["impact_run_id"]
        for item in run["items"]:
            yield "entity", item["entity_id"]
            for key in ROLES:
                yield f"{key}_rev", item[key]["source_version_id"]
            for d in report["decisions"]:
                if d["entity_id"] == item["entity_id"]:
                    yield "scope", d["scope"]
                    yield "record", d["decision_id"]
                    yield "action", d["action"]
    else:
        yield "calibration", report["calibration_id"]
        for ref in report["drawings"]:
            yield f"{ref['role']}_rev", ref["source_version_id"]
        for row in report["ledger"]:
            yield "change_set", row["decision"]["id"]
            yield "action", row["decision"]["action"]
            yield "receipt", row["receipt"]["receipt_id"] if row["receipt"] else None


def pdf(snap):
    if "inspection_report" in snap:
        title, report, content = (
            "발주·준공 높이 검토",
            snap["inspection_report"],
            _inspect,
        )
    else:
        title, report, content = "교목 배치 변경 검토", snap["tree_report"], _tree
    out = io.BytesIO()
    doc = SimpleDocTemplate(
        out,
        pagesize=A4,
        title=title,
        author="GroundCheck Studio",
        leftMargin=41,
        rightMargin=41,
        topMargin=54,
        bottomMargin=47,
    )

    def frame(canvas, doc):
        canvas.setFont(FONT, 9)
        canvas.setFillColor(HexColor(TEAL))
        canvas.drawString(47, 802, "GroundCheck Studio    /    " + title)
        canvas.drawRightString(548, 802, "고정 판본    " + snap["created_at"])
        canvas.setStrokeColor(HexColor("#A3C6BD"))
        canvas.line(47, 794, 548, 794)
        canvas.line(47, 43, 548, 43)
        canvas.setFont(FONT, 8)
        canvas.drawString(47, 28, "보고서    " + report["report_id"])
        canvas.drawRightString(548, 28, f"{doc.page}쪽")

    tag = "합성 검증 자료" if snap["docs"]["scene"]["synthetic"] else "제공 자료 검토"
    trace = [(_p(k, 8, TEAL), _p(v or "-", 8)) for k, v in _trace(report)]
    story = [
        _p(f"{snap['project_name']}    /    {tag}", 10, MUTED),
        _p(title, 21),
        Spacer(1, 9),
        *content(report),
        KeepTogether(
            [
                *_heading("판본 및 결정 추적"),
                _grid(["항목", "고정 식별자"], [103, 397], trace),
            ]
        ),
    ]
    doc.build(story, onFirstPage=frame, onLaterPages=frame)
    return out.getvalue()
