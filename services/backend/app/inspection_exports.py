"""Freeze one document decision set or one CAD placement for fixed_exports.

Only the original drawing parser runs on the worker. Neither the decisions
nor the active branch are looked up again to compose a past report.
"""

from . import impact_jobs, impact_pins, review_snapshot, site_review
from .store import Problem, checked, digest

KINDS = ("inspection_report", "tree_report")
VERSION = "fixed-review/1"


def scope(body):
    selected = [k for k in KINDS if k in body]
    if not selected:
        return None
    if (
        len(selected) > 1
        or body["format"] not in ("pdf", "json")
        or body.get("report_type") != "as_built"
        or any(
            body.get(k)
            for k in (
                "view",
                "detail_glb",
                "include_sections",
                "baseline_context_id",
                "check_run_ids",
                "analysis_run_ids",
                "quantity_run_id",
            )
        )
        or any(body.get("selection", {}).values())
    ):
        raise Problem(
            422,
            "REPORT_SCOPE",
            "검사 실행 또는 교목 한 건만 선택하고 준공 검토 PDF 또는 JSON을 요청하세요.",
        )
    return selected[0]


def _sources(db, snap, references):
    """A content hash alone is not a document identity, even within a project."""
    project = snap["project_id"]
    expected = {}
    for ref in references:
        sid = ref["source_version_id"]
        sha = ref.get("source_sha256") or ref.get("sha256")
        if not sha or expected.setdefault(sid, sha) != sha:
            review_snapshot.mismatch()
    rows = db.execute(
        """SELECT id,document->>'sha256' AS sha FROM source_versions
           WHERE project_id=%s AND id=ANY(%s)""",
        (project, list(expected)),
    )
    if {r["id"]: r["sha"] for r in rows} != expected:
        review_snapshot.mismatch()
    review_snapshot.source_access(db, project, expected)
    snap["sources_used"] = sorted(set(snap["sources_used"]).union(expected))
    known = {r["source_version_id"] for r in snap["source_versions"]}
    snap["source_versions"].extend(
        {"source_version_id": sid, "sha256": sha}
        for sid, sha in sorted(expected.items())
        if sid not in known
    )


def _citations(db, run):
    """Match the pin to its exact import and anchor, never a cell address alone."""
    refs = []
    for item in run["items"]:
        refs.append((item["approval"], None))
        if item["relation"]:
            refs.append((item["relation"], None))
        refs.extend((ref, None) for ref in item["references"])
        for role, doc in run["documents"].items():
            ref = item[role]
            if ref["source_version_id"] != doc["source_version_id"]:
                review_snapshot.mismatch()
            refs.append((ref, doc["import_result_id"]))
    ids = {ref["evidence_id"] for ref, _ in refs if ref["evidence_id"]}
    anchors = {
        row["id"]: row["document"]
        for row in db.execute(
            "SELECT id,document FROM evidence WHERE project_id=%s AND id=ANY(%s)",
            (run["project_id"], sorted(ids)),
        )
    }
    for ref, imported in refs:
        if not ref["evidence_id"]:
            if ref["mm"] is not None or ref["quote"] or not ref["reason"]:
                review_snapshot.mismatch()
            continue
        source = anchors.get(ref["evidence_id"])
        if (
            not source
            or (imported and source.get("import_result_id") != imported)
            or any(
                source.get(k) != ref[k]
                for k in ("source_version_id", "locator", "page")
            )
            or (source.get("quote") or None) != ref["quote"]
        ):
            review_snapshot.mismatch()
    return [ref for ref, _ in refs]


def _inspection(db, snap, selection):
    from . import inspections

    p, bid = snap["project_id"], snap["branch_id"]
    cid = snap["context"]["review_context_id"]
    report = inspections.snapshot(db, p, bid, cid, selection)
    run = report["run"]
    receipt = run["design_receipt"]
    if (
        run["project_id"] != p
        or run["scene_revision_id"] != snap["context"]["scene_revision_id"]
        or receipt["scene_revision_id"] != run["scene_revision_id"]
    ):
        review_snapshot.mismatch()
    _sources(db, snap, [*run["documents"].values(), *_citations(db, run)])
    contexts = {receipt["review_context_id"]}
    if rid := run["impact_run_id"]:
        # Economics belongs to the design change, not each subsequent CSV correction.
        impact = impact_jobs.result_view(db, p, rid)
        pins = impact["pins"]
        if (
            impact["branch_id"] != bid
            or pins["candidate_review_context_id"] != receipt["review_context_id"]
        ):
            review_snapshot.mismatch()
        impact_pins.authorize_business_manifest(
            db, p, pins["source_manifest_version_id"]
        )
        contexts.add(pins["base_review_context_id"])
        report["impact"] = {
            k: impact[k] for k in ("run_id", "pins", "economics", "schedule")
        }
    for context in contexts:
        review_snapshot.owned_context(db, p, bid, context)
    snap["contexts_used"] = sorted(contexts.union(snap["contexts_used"]))
    return report


def _tree(db, actor, snap, selection, proof):
    p = snap["project_id"]
    revision = snap["context"]["scene_revision_id"]
    binding = selection["landscape"]
    site = site_review.pins(db, p, revision, actor, binding, proof)
    snap["landscape_binding"] = proof.basis()
    drawings = site["drawings"]
    _sources(db, snap, drawings)
    ids = [d["source_version_id"] for d in drawings]
    path = selection["tree_path"]
    trail = site_review.history(
        db,
        p,
        revision,
        binding["primary"],
        site["calibration_id"],
        branch_id=snap["branch_id"],
        context_id=snap["context"]["review_context_id"],
        drawing_ids=ids,
        verified=proof.verified,
    )
    # A held proposal from a sibling branch may share the same base scene.
    decisions = [
        d
        for d in trail
        if d["review"]["move"]["path"] == path
        and d["review"]["move"]["drawing_ids"] == ids
        and d["review"]["move"]["branch_id"] == snap["branch_id"]
    ]
    if site_review.positions(decisions).get(path) != site.get("positions", {}).get(
        path
    ):
        raise Problem(
            409,
            "TREE_REPORT_LINEAGE",
            "마지막 이동이 적용된 분기와 도면 묶음에서 보고서를 요청하세요.",
        )
    # The dedicated move contract writes a decision and (only on apply) an
    # event/receipt. Fail closed if the stored operation could also edit a spec.
    rows = db.execute(
        """SELECT c.change_set_id,c.document->'commands' AS commands,
                  r.response->'receipt' AS receipt,e.sequence,e.review_context_id
             FROM change_sets c
             JOIN command_receipts r ON r.project_id=c.project_id
              AND r.operation='review_tree_move'
              AND r.response#>>'{decision,id}'=c.change_set_id
             LEFT JOIN events e ON e.project_id=c.project_id AND e.change_set_id=c.change_set_id
            WHERE c.project_id=%s AND c.branch_id=%s
              AND c.change_set_id=ANY(%s) AND c.document->>'origin'='tree_review'""",
        (p, snap["branch_id"], [d["id"] for d in decisions]),
    )
    events = {r["change_set_id"]: r for r in rows}
    ledger = []
    for decision in decisions:
        entry = events.get(decision["id"])
        if not entry or entry["commands"] != []:
            review_snapshot.mismatch()
        receipt = entry["receipt"]
        if decision["action"] == "apply":
            if (
                not receipt
                or receipt["change_set_id"] != decision["id"]
                or receipt["review_context_id"] != entry["review_context_id"]
                or receipt["event_sequence"] != entry["sequence"]
            ):
                review_snapshot.mismatch()
        elif receipt or entry["sequence"] is not None:
            review_snapshot.mismatch()
        ledger.append(
            {"decision": decision, "receipt": receipt, "commands": entry["commands"]}
        )
    return {
        "tree_path": path,
        "drawings": drawings,
        "binding_sha256": site["binding_sha256"],
        "calibration_id": site["calibration_id"],
        "matrix": site["matrix"],
        "position": site.get("positions", {}).get(path),
        "ledger": ledger,
    }


def pin(db, actor, snap, kind, body, proof):
    report = (
        _inspection(db, snap, body[kind])
        if kind == "inspection_report"
        else _tree(db, actor, snap, body[kind], proof)
    )
    report.update(
        version=VERSION,
        project_id=snap["project_id"],
        branch_id=snap["branch_id"],
        scene_revision_id=snap["context"]["scene_revision_id"],
        review_context_id=snap["context"]["review_context_id"],
        scene_sha256=digest(snap["docs"]["scene"]),
    )
    report["input_sha256"] = digest(report)
    snap[kind] = report
    # access.mutate serializes enqueue within this project. New decisions,
    # different formats and different actors must not reuse one another's files.
    row = db.execute(
        """SELECT r.id FROM export_runs r JOIN jobs j
              ON j.project_id=r.project_id AND j.job_id=r.id
            WHERE r.project_id=%s AND r.branch_id=%s AND r.context_id=%s AND r.actor=%s
              AND r.snapshot->>'format'=%s AND r.snapshot->%s::text->>'input_sha256'=%s
              AND j.status IN ('queued','running','succeeded')
            ORDER BY r.sequence DESC LIMIT 1""",
        (
            report["project_id"],
            report["branch_id"],
            report["review_context_id"],
            actor,
            body["format"],
            kind,
            report["input_sha256"],
        ),
    ).fetchone()
    return row and row["id"]


def resolve(snap, actor, rid):
    """Materialize the selected original from the pinned read-only drawing set."""
    if report := snap.get("tree_report"):
        ids = tuple(d["source_version_id"] for d in report["drawings"][1:])
        site = site_review.review(
            report["project_id"],
            report["scene_revision_id"],
            actor,
            ids,
            branch_id=report["branch_id"],
            context_id=report["review_context_id"],
        )
        if (
            "binding_sha256" in report
            and report["binding_sha256"] != site["binding_sha256"]
        ):
            review_snapshot.mismatch()
        if any(site[k] != report[k] for k in ("drawings", "calibration_id", "matrix")):
            review_snapshot.mismatch()
        matches = [
            t for t in site["layers"]["trees"] if t["path"] == report["tree_path"]
        ]
        if len(matches) != 1:
            raise Problem(422, "TREE_PATH", "교목 원문 배치 경로가 없거나 중복됩니다.")
        tree = checked("SiteTree", matches[0])
        position = report["position"]
        if (position is None and tree.get("move_id")) or (
            position
            and (
                tree.get("move_id") != position["id"]
                or tree["xy"] != position["target_xy"]
            )
        ):
            review_snapshot.mismatch()
        report["tree"] = tree
        report["impact"] = {
            "spec_changes": 0,
            "new_orders": 0,
            "order_edits": 0,
            "completion_claims": 0,
            "added_cost_krw": None,
            "reason": "교목 위치 검토에 연결된 발주·준공 변경 명령이 없습니다. 별도 단가·작업량 근거가 없어 추가비는 미산정입니다.",
        }
    elif not (report := snap.get("inspection_report")):
        return
    if report["version"] != VERSION:
        raise Problem(
            409, "ENGINE_VERSION_CHANGED", "설치된 검토 양식으로 다시 요청하세요."
        )
    report["report_id"] = rid
    report["payload_sha256"] = digest(report)
