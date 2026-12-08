"""Three-way review of saved scenes; only selected, reproducible edits go through Apply."""

from uuid import uuid4

from . import commands, review_snapshot
from .asbuilt_approvals import require_etag
from .store import Problem, checked, insert_row, read_one, scene


def ancestry(db, p, rid):
    return [
        r["id"]
        for r in db.execute(
            """WITH RECURSIVE parents(id,depth) AS (
        SELECT %s::text,0 UNION ALL SELECT s.parent_revision_id,a.depth+1
        FROM parents a JOIN scenes s ON s.project_id=%s AND s.scene_revision_id=a.id
        WHERE s.parent_revision_id IS NOT NULL) SELECT id FROM parents ORDER BY depth""",
            (rid, p),
        )
    ]


def guard(db, p, change):
    pin = read_one(db, "merge_inputs", "change_set_id", p, change["change_set_id"])
    for bid, version, cid in (
        (pin["source_branch_id"], pin["source_version"], pin["source_context_id"]),
        (change["branch_id"], pin["target_version"], change["base_review_context_id"]),
    ):
        branch = read_one(db, "branches", "branch_id", p, bid)
        if (
            branch["branch_version"] != version
            or branch["active_review_context_id"] != cid
        ):
            raise Problem(
                409,
                "MERGE_STALE",
                "A reviewed branch advanced. Compare the current versions again.",
            )
        review_snapshot.context_access(db, p, cid)
    review_snapshot.context_access(db, p, pin["base_context_id"])


def delta_labels(before, after):
    if before is None:
        return ["added"]
    if after is None:
        return ["deleted"]
    differences = [
        k for k in sorted(after.keys() | before.keys()) if before.get(k) != after.get(k)
    ]
    if "properties" in differences:
        left = {x["key"]: x for x in before["properties"]}
        right = {x["key"]: x for x in after["properties"]}
        differences.extend(
            k for k in sorted(left.keys() | right.keys()) if left.get(k) != right.get(k)
        )
    return differences


def changes_for(eid, current, candidate):
    args = {"entity_id": eid, "requirement_ids": []}
    if current is None:
        return [{"type": "add_entity", "entity": candidate, "requirement_ids": []}]
    if candidate is None:
        return [{**args, "type": "delete_entity", "reason": "검토한 분기의 삭제 반영"}]
    output = []
    before = {x["key"]: x for x in current["properties"]}
    after = {x["key"]: x for x in candidate["properties"]}
    if before.keys() - after.keys() or any(
        current.get(k) != candidate.get(k)
        for k in current.keys() | candidate.keys()
        if k not in ("geometry", "properties", "locked")
    ):
        raise Problem(
            422,
            "MERGE_REVIEW_REQUIRED",
            "This source or metadata change requires reviewed import.",
        )
    for k, prop in after.items():
        if prop != before.get(k):
            output.append({**args, "type": "set_property", "property": prop})
    if current["geometry"] != candidate["geometry"]:
        output.append(
            {**args, "type": "replace_geometry", "geometry": candidate["geometry"]}
        )
    if current["locked"] != candidate["locked"]:
        output.append(
            {
                **args,
                "type": "set_lock",
                "locked": candidate["locked"],
                "reason": "검토한 잠금 변경",
            }
        )
    return output


def compare(db, p, actor, body, etag):
    checked("MergePreviewRequest", body)
    src, dst = (
        read_one(db, "branches", "branch_id", p, body[key])
        for key in ("source_branch_id", "target_branch_id")
    )
    if src["branch_id"] == dst["branch_id"]:
        raise Problem(422, "SAME_BRANCH", "Choose two distinct branches.")
    if etag:
        require_etag(etag, dst["branch_version"])
    if (
        body.get("source_version", src["branch_version"]) != src["branch_version"]
        or body.get("target_version", dst["branch_version"]) != dst["branch_version"]
    ):
        raise Problem(409, "MERGE_STALE", "The source or target branch advanced.")
    left = set(ancestry(db, p, src["head_revision_id"]))
    ancestor = next(
        (r for r in ancestry(db, p, dst["head_revision_id"]) if r in left), None
    )
    base = review_snapshot.context_access(db, p, body["base_review_context_id"])
    belongs = db.execute(
        "SELECT 1 FROM branch_review_contexts WHERE project_id=%s AND context_id=%s AND branch_id=ANY(%s)",
        (p, body["base_review_context_id"], [src["branch_id"], dst["branch_id"]]),
    ).fetchone()
    if not ancestor or ancestor != base["scene_revision_id"] or not belongs:
        raise Problem(
            422,
            "NO_COMMON_BASE",
            "Select the shared ancestor of the two reviewed scenes.",
        )
    target = review_snapshot.owned_context(
        db, p, dst["branch_id"], dst["active_review_context_id"]
    )
    source = review_snapshot.owned_context(
        db, p, src["branch_id"], src["active_review_context_id"]
    )
    baseline, current, candidate = (
        {e["entity_id"]: e for e in scene(db, p, c["scene_revision_id"])["entities"]}
        for c in (base, target, source)
    )
    resolution = body.get("resolutions", {})
    changes = []
    for eid in sorted(baseline.keys() | current.keys() | candidate.keys()):
        b, c, s = baseline.get(eid), current.get(eid), candidate.get(eid)
        if b == c == s:
            continue
        changes.append(
            dict(
                entity_id=eid,
                base=b,
                current=c,
                candidate=s,
                conflict=(c != b and s != b and c != s),
                changes=delta_labels(b, s) if s != b else ["target_only"],
            )
        )
    criteria = [
        dict(key=k, base=base[k], current=target[k], candidate=source[k])
        for k in base
        if k.endswith("_version_id") and len({base[k], target[k], source[k]}) > 1
    ]
    if src["active_impact_basis_version_id"] != dst["active_impact_basis_version_id"]:
        criteria.append(
            dict(
                key="impact_basis_version_id",
                base=None,
                current=dst["active_impact_basis_version_id"],
                candidate=src["active_impact_basis_version_id"],
            )
        )
    conflicts = {d["entity_id"] for d in changes if d["conflict"]}
    selected = set(
        body.get(
            "selected_entity_ids",
            [d["entity_id"] for d in changes if d["base"] != d["candidate"]],
        )
    )
    if set(resolution) - conflicts or selected - {d["entity_id"] for d in changes}:
        review_snapshot.mismatch()
    open_conflicts = (conflicts & selected) - resolution.keys()
    reqs = []
    if (
        base["requirement_set_version_id"] != source["requirement_set_version_id"]
        and target["requirement_set_version_id"] != source["requirement_set_version_id"]
    ):

        def reqmap(c):
            return {
                x["requirement_id"]: x
                for x in read_one(
                    db, "requirement_sets", "id", p, c["requirement_set_version_id"]
                )["document"]["requirements"]
            }

        a, b = reqmap(target), reqmap(source)
        reqs = sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))
    out = dict(
        merge_preview_id=str(uuid4()),
        change_set_id=None,
        preview=None,
        conflicting_entity_ids=sorted(open_conflicts),
        conflicting_requirement_ids=reqs,
        warnings=[],
        ancestor_scene_revision_id=ancestor,
        entity_changes=changes,
        criteria_changes=criteria,
        source_version=src["branch_version"],
        target_version=dst["branch_version"],
    )
    from .meeting import meeting
    from collections import defaultdict

    def results(branch):
        rows = meeting(
            db, p, branch["branch_id"], branch["active_review_context_id"], actor
        )["snapshot"]["report_rows"]
        grouped = defaultdict(list)
        for group, item, *values in rows:
            if group != "원문 근거":
                grouped[group, item].append(" · ".join(v for v in values if v))
        return grouped

    current_rows, candidate_rows = results(dst), results(src)
    out["review_differences"] = [
        dict(
            group=k[0], item=k[1], current=current_rows[k], candidate=candidate_rows[k]
        )
        for k in sorted(current_rows.keys() | candidate_rows.keys())
        if current_rows[k] != candidate_rows[k]
    ]
    if criteria:
        out["warnings"].append(
            "검토 기준이 다릅니다. 대상 분기의 요구·자료·업무 기준으로 재검토하세요."
        )
    if open_conflicts or "selected_entity_ids" not in body:
        return checked("MergePreview", out)
    if "source_version" not in body or "target_version" not in body or not etag:
        raise Problem(
            428,
            "ETAG_REQUIRED",
            "Specify both reviewed branch versions and the target ETag.",
        )
    ops = []
    chosen = {}
    for d in changes:
        eid = d["entity_id"]
        if (
            eid not in selected
            or resolution.get(eid) == "current"
            or d["candidate"] in (d["base"], d["current"])
        ):
            continue
        chosen[eid] = d["candidate"]
        ops.extend(changes_for(eid, d["current"], d["candidate"]))
    if ops:
        change = checked(
            "ChangeSet",
            dict(
                change_set_id=str(uuid4()),
                project_id=p,
                branch_id=dst["branch_id"],
                base_review_context_id=target["review_context_id"],
                base_scene_revision_id=target["scene_revision_id"],
                origin="merge",
                reason="검토한 분기 변경 통합",
                commands=ops,
                evidence_ids=[],
            ),
        )
        commands.store_change(db, p, change)
        insert_row(
            db,
            "merge_inputs",
            dict(
                project_id=p,
                change_set_id=change["change_set_id"],
                source_branch_id=src["branch_id"],
                source_version=src["branch_version"],
                source_context_id=source["review_context_id"],
                target_version=dst["branch_version"],
                base_context_id=base["review_context_id"],
            ),
        )
        out["preview"] = commands.preview(db, p, change["change_set_id"], actor)
        produced = {
            e["entity_id"]: e
            for e in scene(db, p, out["preview"]["candidate_scene_revision_id"])[
                "entities"
            ]
        }
        if any(produced.get(k) != v for k, v in chosen.items()):
            raise Problem(
                409,
                "MERGE_CONTENT_MISMATCH",
                "The proposed edits do not reproduce the selected source objects.",
            )
        out["change_set_id"] = change["change_set_id"]
    return checked("MergePreview", out)
