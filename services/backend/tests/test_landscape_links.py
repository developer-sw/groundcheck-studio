"""Synthetic sheets only. No private plans, handles, filenames or quantities."""

from concurrent.futures import ThreadPoolExecutor
from itertools import permutations
from uuid import uuid4

from services.backend.app import (
    site_editions,
    site_lineage,
    site_review,
    source_objects,
)
from services.backend.app.store import Problem, connect
from services.backend.tests import test_export_detail_lifecycle
from services.backend.tests.test_cad_buildings import bytes_of, drawing
from services.backend.tests.test_collaboration_exports import drain, ok
from services.backend.tests.test_export_detail_lifecycle import (
    bind_drawings,
    download,
    request_for,
    run,
)
from services.backend.tests.test_import_flow import branch_info, upload
from services.backend.tests.test_projects import write
from services.backend.tests.test_site_review import sheet
from services.backend.tests.test_study_branches import fork

site = test_export_detail_lifecycle.site


def address(project, ctx):
    return project + "/scenes/" + ctx["scene_revision_id"]


def scope(ctx, branch="branch_main"):
    return {"review_context_id": ctx["review_context_id"], "branch_id": branch}


def test_scene_reports_missing_link_without_silently_choosing_uploads(client, site):
    p, _, _ = site
    ctx, _ = branch_info(client, p)
    state = ok(client.get(address(p, ctx) + "/landscape-binding", params=scope(ctx)))
    assert state["status"] == "none"
    assert not state.get("binding")


def test_role_order_is_not_a_set(client, site):
    p, _, _ = site
    binding = bind_drawings(client, p)
    ctx, _ = branch_info(client, p)
    path = address(p, ctx) + "/landscape"
    for values in permutations(binding.values()):
        selected = dict(zip(binding, values, strict=True))
        res = client.get(path, params={**scope(ctx), **selected})
        if selected == binding:
            assert res.status_code == 200, res.text
            assert len(res.json()["layers"]["trees"]) == 1
        else:
            assert res.status_code == 422, selected
            assert res.json()["code"] == "SITE_ROLE_CONFLICT"


def test_verified_sheets_with_zero_placements_are_distinct_from_a_missing_file(
    client, site
):
    p, _, _ = site
    files = {}
    for role in site_lineage.ROLES[1:]:
        files[role] = upload(
            client,
            p,
            "same-name.dxf",
            "image/vnd.dxf",
            "dxf",
            bytes_of(sheet(drawing(), role)),
        )["source_version_id"]
    base, tag = branch_info(client, p)
    link = link_to(client, p, base, files)
    ok(write(client, "POST", address(p, base) + "/landscape-binding", link, etag=tag))
    ctx, _ = branch_info(client, p)
    assert state(client, p, ctx)["status"] == "linked"
    data = ok(
        client.get(address(p, ctx) + "/landscape", params={**scope(ctx), **files})
    )
    assert not data["comparison_only"] and not data["layers"]["trees"]
    assert not data["layers"]["fixtures"] and not data["layers"]["areas"]


def check_link(ctx, binding):
    return {
        "action": "check",
        "branch_id": "branch_main",
        "base_review_context_id": ctx["review_context_id"],
        "binding": binding,
    }


def link_to(client, project, ctx, binding):
    path = address(project, ctx) + "/landscape-binding"
    check = check_link(ctx, binding)
    verified = ok(write(client, "POST", path, check))
    assert verified["status"] == "candidate"
    return {
        **check,
        "action": "connect",
        "reason": "reviewed heading and reference",
        "proof_sha256": verified["proof_sha256"],
    }


def state(client, project, ctx, branch="branch_main"):
    return ok(
        client.get(
            address(project, ctx) + "/landscape-binding", params=scope(ctx, branch)
        )
    )


def alternate_sheet(client, project, binding, role="facility"):
    doc = sheet(drawing(), role)
    doc.modelspace().add_circle((600, 400), 50)
    other = upload(
        client, project, role + ".dxf", "image/vnd.dxf", "dxf", bytes_of(doc)
    )["source_version_id"]
    return {**binding, role: other}


def test_connect_disconnect_and_branch_restore_use_context_not_scene_or_upload_order(
    client, site
):
    p, _, _ = site
    files = bind_drawings(client, p, attach=False)
    initial, tag = branch_info(client, p)
    url = address(p, initial) + "/landscape-binding"
    assert state(client, p, initial)["status"] == "unproven"
    cmd = link_to(client, p, initial, files)
    assert state(client, p, initial)["status"] == "unproven"
    assert write(client, "POST", url, cmd).status_code == 428
    assert (
        write(client, "POST", url, dict(cmd, reason=" "), etag=tag).status_code == 422
    )
    assert (
        write(client, "POST", url, dict(cmd, proof_sha256="0" * 64), etag=tag).json()[
            "code"
        ]
        == "SITE_STALE_PROOF"
    )
    key = str(uuid4())
    receipt = ok(write(client, "POST", url, cmd, etag=tag, key=key))
    current, tag2 = branch_info(client, p)
    assert (
        initial["scene_revision_id"]
        == current["scene_revision_id"]
        == receipt["scene_revision_id"]
    )
    assert (
        receipt["prior_context_id"]
        == initial["review_context_id"]
        != receipt["review_context_id"]
    )
    confirmed = state(client, p, current)
    assert confirmed["status"] == "linked"
    assert confirmed["binding"] == files
    assert confirmed["origin"] == "manual"
    assert confirmed["proof_sha256"] == receipt["proof_sha256"]
    assert confirmed["proof_sha256"] != cmd["proof_sha256"]
    assert len(confirmed["dependencies"]["imports"]) == 1
    assert state(client, p, initial)["status"] == "unproven"
    sibling = ok(
        fork(client, p, current["review_context_id"], from_branch_id="branch_main"), 201
    )["branch_id"]
    shared = state(client, p, current, sibling)
    assert shared["inherited"] and shared["binding"] == files
    assert shared["proof_sha256"] != confirmed["proof_sha256"]
    alt = alternate_sheet(client, p, files)
    change = link_to(client, p, current, alt)
    assert state(client, p, current) == confirmed
    preview = ok(
        client.get(
            address(p, current) + "/landscape",
            params={**scope(current), **alt, "comparison": True},
        )
    )
    assert preview["comparison_only"] and not preview.get("tree_moves")
    assert preview["binding_sha256"] == change["proof_sha256"]
    assert (
        client.get(
            address(p, current) + "/landscape", params={**scope(current), **alt}
        ).json()["code"]
        == "SITE_VERSION_CONFLICT"
    )
    next_receipt = ok(write(client, "POST", url, change, etag=tag2))
    updated, tag3 = branch_info(client, p)
    assert state(client, p, updated)["binding"] == alt
    assert state(client, p, current) == confirmed
    assert state(client, p, current, sibling) == shared
    assert (
        client.get(url, params=scope(updated, sibling)).json()["code"]
        == "SITE_CONTEXT_MISMATCH"
    )
    assert ok(client.get(url))["status"] == "ambiguous"
    assert ok(write(client, "POST", url, cmd, etag=tag, key=key)) == receipt
    assert (
        write(
            client, "POST", url, dict(cmd, reason="changed"), etag=tag, key=key
        ).json()["code"]
        == "IDEMPOTENCY_PAYLOAD_MISMATCH"
    )
    assert (
        write(client, "POST", url, change, etag=tag2).json()["code"]
        == "CONTEXT_CONFLICT"
    )
    disconnect = {
        "action": "disconnect",
        "branch_id": "branch_main",
        "base_review_context_id": next_receipt["review_context_id"],
        "reason": "hold",
    }
    ok(write(client, "POST", url, disconnect, etag=tag3))
    detached, _ = branch_info(client, p)
    assert state(client, p, detached)["status"] == "detached"
    assert state(client, p, updated)["binding"] == alt
    assert (
        client.get(
            address(p, current) + "/landscape", params={**scope(detached), **files}
        ).json()["code"]
        == "SITE_NOT_LINKED"
    )
    assert (
        ok(client.get(address(p, current)))["scene_revision_id"]
        == initial["scene_revision_id"]
    )


def test_registration_checks_do_not_grant_a_write_or_bypass_conflict(client, site):
    project, _, _ = site
    files = bind_drawings(client, project, attach=False)
    ctx, tag = branch_info(client, project)
    url = address(project, ctx) + "/landscape-binding"
    cmd = link_to(client, project, ctx, files)
    ok(write(client, "PUT", project + "/members/local-viewer", {"role": "viewer"}))
    assert (
        write(client, "POST", url, cmd, actor="local-viewer", etag=tag).status_code
        == 403
    )
    wrong = {**files, "primary": files["planting"], "planting": files["primary"]}
    check = ok(write(client, "POST", url, check_link(ctx, wrong)))
    assert check["status"] == "conflict"
    assert not check.get("proof_sha256")
    assert [x["role"] for x in check["checks"] if x["status"] == "conflict"] == [
        "primary",
        "planting",
    ]
    assert (
        write(client, "POST", url, dict(cmd, binding=wrong), etag=tag).json()["code"]
        == "SITE_ROLE_CONFLICT"
    )
    doc = sheet(drawing(), "facility")
    doc.layout().delete_entity(doc.layout().query("TEXT")[1])
    sid = upload(client, project, "renamed.dxf", "image/vnd.dxf", "dxf", bytes_of(doc))[
        "source_version_id"
    ]
    held = {**files, "facility": sid}
    assert (
        ok(write(client, "POST", url, check_link(ctx, held)))["status"] == "unverified"
    )
    assert (
        write(client, "POST", url, dict(cmd, binding=held), etag=tag).json()["code"]
        == "SITE_ROLE_UNVERIFIED"
    )
    assert (
        write(
            client,
            "POST",
            url,
            dict(cmd, binding=dict(files, planting=files["primary"])),
            etag=tag,
        ).json()["code"]
        == "SITE_FILE_SET"
    )
    assert state(client, project, ctx)["status"] == "unproven"
    with connect() as db:
        assert (
            db.execute(
                "SELECT count(*) AS n FROM landscape_links WHERE project_id=%s",
                (ctx["project_id"],),
            ).fetchone()["n"]
            == 0
        )
    assert branch_info(client, project) == (ctx, tag)


def test_no_warm_layer_or_export_on_missing_or_changed_source(
    client, site, monkeypatch
):
    p, _, _ = site
    files = bind_drawings(client, p)
    ctx, _ = branch_info(client, p)
    url = address(p, ctx) + "/landscape"
    first = ok(client.get(url, params={**scope(ctx), **files}))
    assert first["binding_sha256"] == state(client, p, ctx)["proof_sha256"]
    req = request_for(client, p)
    req["detail_glb"]["landscape"] = files

    def missing(_):
        raise Problem(503, "STORAGE_UNAVAILABLE", "no read")

    with monkeypatch.context() as patch:
        patch.setattr(source_objects, "get_blob", missing)
        res = state(client, p, ctx)
        assert res["status"] == "unavailable" and "binding" not in res
        assert client.get(url, params={**scope(ctx), **files}).status_code == 503
        assert (
            write(client, "POST", p + "/exports", req).json()["code"]
            == "STORAGE_UNAVAILABLE"
        )
        patch.setattr(source_objects, "get_blob", lambda _: b"unexpected content")
        assert state(client, p, ctx)["code"] == "STORAGE_INTEGRITY"
    assert state(client, p, ctx)["status"] == "linked"
    assert ok(client.get(url, params={**scope(ctx), **files})) == first
    # A new installed edition is not a reason to reinterpret an existing proof.
    # Losing the reader pinned in that proof is a hard failure, even on a cache hit.
    edition = state(client, p, ctx)["dependencies"]["reader"]
    monkeypatch.delitem(site_editions.READERS, edition)
    assert state(client, p, ctx)["status"] == "stale"
    assert client.get(url, params={**scope(ctx), **files}).status_code == 409
    assert (
        write(client, "POST", p + "/exports", req).json()["code"]
        == "SITE_BASIS_CHANGED"
    )


def test_reader_upgrade_requires_recheck_and_keeps_cached_history(
    client, site, monkeypatch
):
    p, _, _ = site
    with monkeypatch.context() as legacy:
        legacy.setattr(site_editions, "LATEST", site_editions.ORIGINAL)
        binding = bind_drawings(client, p)
        old, tag = branch_info(client, p)
        original_proof = link_to(client, p, old, binding)
        path = address(p, old) + "/landscape"
        params = {**scope(old), **binding}
        saved = ok(client.get(path, params=params))
        assert saved["binding_sha256"] == original_proof["proof_sha256"]

    link = path + "-binding"
    assert state(client, p, old)["available_reader"] == site_editions.LATEST
    obsolete = write(client, "POST", link, original_proof, etag=tag)
    assert obsolete.status_code == 409
    candidate = link_to(client, p, old, binding)
    assert candidate["proof_sha256"] != original_proof["proof_sha256"]
    preview = ok(client.get(path, params={**params, "comparison": True}))
    assert (
        preview["comparison_only"]
        and preview["binding_sha256"] == candidate["proof_sha256"]
    )
    assert branch_info(client, p) == (old, tag)
    assert ok(client.get(path, params=params)) == saved
    receipt = ok(write(client, "POST", link, candidate, etag=tag))
    new, _ = branch_info(client, p)
    assert new["scene_revision_id"] == old["scene_revision_id"]
    assert new["review_context_id"] != old["review_context_id"]
    current = state(client, p, new)
    assert current["dependencies"]["reader"] == site_editions.LATEST
    assert current["proof_sha256"] == receipt["proof_sha256"]
    assert "available_reader" not in current
    assert ok(client.get(path, params=params)) == saved


def test_duplicate_role_parameter_is_never_resolved_by_query_order(client, site):
    project, _, _ = site
    files = bind_drawings(client, project)
    ctx, _ = branch_info(client, project)
    params = [("primary", files["green"]), *files.items(), *scope(ctx).items()]
    result = client.get(address(project, ctx) + "/landscape", params=params)
    assert result.status_code == 422
    assert result.json()["code"] == "SITE_DUPLICATE_PARAMETER"


def test_link_correction_isolates_an_invalid_approval_and_derived_edits(monkeypatch):
    correct = ["base", "area", "trees", "plants", "equipment"]
    swapped = [*correct[:3], "equipment", "plants"]
    prior = [*correct[:4], "older"]

    def applied(name, path, sheets, previous=None):
        return {
            "id": name,
            "action": "apply",
            "review": {
                "move": {"path": path, "drawing_ids": sheets},
                "previous_id": previous,
            },
        }

    lineage = [
        applied("real", "a", prior),
        applied("legacy", "a", swapped, "real"),
        applied("other", "b", correct),
        applied("dependent", "a", correct, "legacy"),
        applied("rechecked", "a", correct, "real"),
    ]
    monkeypatch.setattr(site_review, "decisions", lambda *a, **kw: lineage)
    excluded = []
    trail = site_review.history(
        None,
        "p",
        "scene",
        "trees",
        "cal",
        drawing_ids=correct,
        verified=[prior],
        excluded=excluded,
    )
    assert [d["id"] for d in trail] == ["real", "other", "rechecked"]
    assert excluded == ["legacy", "dependent"]


def test_replacing_a_verified_facility_drawing_preserves_valid_tree_position(
    client, site
):
    p, _, _ = site
    files = bind_drawings(client, p)
    ctx, tag = branch_info(client, p)
    original = ok(
        client.get(address(p, ctx) + "/landscape", params={**scope(ctx), **files})
    )
    (tree,) = original["layers"]["trees"]
    move = {
        "branch_id": "branch_main",
        "base_review_context_id": ctx["review_context_id"],
        "base_scene_revision_id": ctx["scene_revision_id"],
        "calibration_id": original["calibration_id"],
        "drawing_ids": [x["source_version_id"] for x in original["drawings"]],
        "path": tree["path"],
        "label": "test",
        "delta_m": [1, 0],
        "light": {"mode": "fixed", "azimuth_deg": 0, "elevation_deg": 32},
        "days": [],
        "inverse_of": None,
    }
    url = address(p, ctx) + "/tree-moves"
    preview = {
        "action": "preview",
        "move": move,
        "reason": "test",
        "preview_sha256": None,
    }
    review = ok(write(client, "POST", url, preview, etag=tag))["review"]
    apply = dict(preview, action="apply", preview_sha256=review["preview_sha256"])
    result = ok(write(client, "POST", url, apply, etag=tag))
    adopted, tag = branch_info(client, p)
    alternate = alternate_sheet(client, p, files)
    change = link_to(client, p, adopted, alternate)
    ack = ok(
        write(
            client, "POST", address(p, adopted) + "/landscape-binding", change, etag=tag
        )
    )
    new, _ = branch_info(client, p)
    updated = ok(
        client.get(address(p, new) + "/landscape", params={**scope(new), **alternate})
    )
    assert updated["binding_sha256"] == ack["proof_sha256"]
    assert not updated.get("excluded_tree_moves")
    assert updated["layers"]["trees"][0]["xy"] == review["target_xy"] != tree["xy"]
    assert updated["tree_moves"] == [result["decision"]]
    assert state(client, p, adopted)["binding"] == files


def test_pending_job_stays_on_requested_tuple_after_concurrent_replacement(
    client, site
):
    p, _, _ = site
    original = bind_drawings(client, p)
    first, tag = branch_info(client, p)
    alt = alternate_sheet(client, p, original)
    initial = request_for(client, p)
    initial["detail_glb"]["landscape"] = original
    pending = run(client, p, initial)["job_id"]
    assert run(client, p, initial)["job_id"] == pending
    command = link_to(client, p, first, alt)
    url = address(p, first) + "/landscape-binding"
    keys = [str(uuid4()), str(uuid4())]
    with ThreadPoolExecutor(2) as pool:
        attempts = list(
            pool.map(
                lambda key: write(client, "POST", url, command, etag=tag, key=key), keys
            )
        )
    assert sorted(r.status_code for r in attempts) == [200, 409]
    new, _ = branch_info(client, p)
    assert state(client, p, new)["binding"] == alt
    assert state(client, p, first)["binding"] == original
    assert run(client, p, initial)["job_id"] == pending
    updated = request_for(client, p)
    updated["detail_glb"]["landscape"] = alt
    next_id = run(client, p, updated)["job_id"]
    assert pending != next_id
    drain()
    for job, ctx, binding in ((pending, first, original), (next_id, new, alt)):
        glb, _ = download(client, p, job)
        metadata = glb.doc["scenes"][0]["extras"]
        assert metadata["review_context_id"] == ctx["review_context_id"]
        assert [
            x["source_version_id"] for x in metadata["site"]["drawings"][1:]
        ] == list(binding.values())
        # No legacy evidence is created by merely checking or enqueueing.
        with connect() as db:
            old = site_lineage._legacy(
                db, ctx["project_id"], "branch_main", ctx["review_context_id"]
            )
        assert old["ids"][1:] == list(binding.values()) and old["evidence"] == [
            "export:" + job
        ]


def test_unavailable_sheet_during_publication_does_not_create_a_file(
    client, site, monkeypatch
):
    p, _, _ = site
    files = bind_drawings(client, p)
    first, _ = branch_info(client, p)
    before = state(client, p, first)
    spec = request_for(client, p)
    spec["detail_glb"]["landscape"] = files
    job = run(client, p, spec)["job_id"]
    with connect() as db:
        assert (
            site_lineage._legacy(
                db, first["project_id"], "branch_main", first["review_context_id"]
            )
            == {}
        )

    def missing(_):
        raise Problem(503, "STORAGE_UNAVAILABLE", "simulated storage loss")

    with monkeypatch.context() as patch:
        patch.setattr(source_objects, "get_blob", missing)
        drain()
    result = ok(client.get(p + "/jobs/" + job))
    assert (
        result["status"] == "failed" and result["error_code"] == "STORAGE_UNAVAILABLE"
    )
    assert client.get(p + "/artifacts/" + job).status_code == 404
    assert state(client, p, first) == before
    with connect() as db:
        assert (
            site_lineage._legacy(
                db, first["project_id"], "branch_main", first["review_context_id"]
            )
            == {}
        )
    retry = run(client, p, spec)["job_id"]
    assert retry != job
    drain()
    assert (
        download(client, p, retry)[0].doc["scenes"][0]["extras"]["site"]["drawings"]
        == before["drawings"]
    )


def test_inconsistent_prior_witnesses_cannot_resolve_to_the_latest_export():
    sheets = [
        {"role": role, "source_version_id": "source-" + role, "sha256": str(i) * 64}
        for i, role in enumerate(site_lineage.ROLES)
    ]
    issued = {"calibration": "site", "id": "publication", "drawings": sheets}
    ids = [v["source_version_id"] for v in sheets]
    accepted = {
        "move": {"drawing_ids": ids, "calibration_id": "site"},
        "receipt": "accepted",
    }

    class Rows:
        def __init__(self, exports, receipts):
            self.results = iter((exports, receipts))

        def execute(self, *args):
            return next(self.results)

    def lookup(exports, receipts):
        return site_lineage._legacy(
            Rows(exports, receipts), "project", "branch", "context"
        )

    assert lookup([], []) == {}
    assert lookup([issued], [accepted])["ids"] == ids
    assert lookup([], [accepted])["origin"] == "receipt"
    assert lookup([issued, dict(issued, calibration="other")], [])["ambiguous"]
    assert lookup([issued, dict(issued, drawings=list(reversed(sheets)))], [])[
        "ambiguous"
    ]
    assert lookup(
        [
            issued,
            dict(issued, drawings=[*sheets[:-1], dict(sheets[-1], sha256="a" * 64)]),
        ],
        [],
    )["ambiguous"]
    assert lookup(
        [issued],
        [dict(accepted, move=dict(accepted["move"], drawing_ids=[*ids[:-1], "other"]))],
    )["ambiguous"]


def test_generation_forks_carry_the_pinned_detach_decision(client):
    from services.backend.tests import test_generation_jobs as generator

    prepare, tag = generator.inputs(client)
    main = ok(client.get(generator.BRANCH))
    path = generator.DEMO + "/scenes/" + main["head_revision_id"] + "/landscape-binding"
    request = {
        "branch_id": main["branch_id"],
        "base_review_context_id": prepare["review_context_id"],
        "action": "disconnect",
        "reason": "Check building-only studies",
    }
    receipt = ok(write(client, "POST", path, request, etag=tag))
    body, tag = generator.inputs(client, updated=False)
    assert body["review_context_id"] == receipt["review_context_id"]
    saved = generator.run(client, generator.start(client, body, tag))
    assert saved["candidate_branch_ids"]
    for bid in saved["candidate_branch_ids"]:
        branch = ok(client.get(generator.DEMO + "/branches/" + bid))
        old = state(
            client,
            generator.DEMO,
            {
                "scene_revision_id": branch["head_revision_id"],
                "review_context_id": branch["active_review_context_id"],
            },
            bid,
        )
        assert old["status"] == "detached"
