"""GC-03. Public examples use only CAD generated from gc03_fixture."""

import math
from copy import deepcopy
from uuid import uuid4

import pytest
from ezdxf.enums import TextEntityAlignment

from services.backend.app import (
    cad_buildings,
    cad_height_lines,
    import_jobs,
    zone_decisions,
)
from services.backend.app.adapters.dxf import parse
from services.backend.tests.gc03_fixture import drawing, place, study
from services.backend.tests.test_cad_buildings import ENTRY, bytes_of
from services.backend.tests.test_cad_closure import batch, pin_mapping
from services.backend.tests.test_import_flow import (
    apply,
    branch_info,
    new_project,
    result,
    upload,
)
from services.backend.tests.test_projects import write
from services.backend.tests.test_reimport import manual, undo

ENTRIES = [
    {**ENTRY, "source_path": "FACES"},
    {**ENTRY, "source_path": "LEVELS", "target_field": "building_floor"},
    {**ENTRY, "source_path": "NAMES", "target_field": "building_number"},
]
IDENTITY = [1, 0, 0, 0, 1, 0, 0, 0, 1]


def decision(proposal, state="assumed"):
    common = {
        "handle": proposal["handle"],
        "basis_hash": proposal["basis_hash"],
        "state": state,
    }
    if state == "held":
        return common
    return {
        **common,
        "floor_height_m": 3.0,
        "base_m": 2.5,
        "offsets_m": {c["boundary_id"]: 0 for c in proposal["cuts"]},
    }


def inspect(doc, decisions=(), *, matrix=IDENTITY, sid="edition", job="j1"):
    parsed = parse(bytes_of(doc), version=3)
    items = parsed["items"]
    keys = [i["key"] for i in items if i["layer"] == "FACES"]

    def anchor(key):
        return job + "-" + key

    review = cad_buildings.review(
        items, keys, {}, anchor, entries=ENTRIES, matrix=matrix
    )
    cad_buildings.review_zones(parsed, review, matrix, anchor, sid, None, decisions)
    return review


def test_common_edges_keep_repeated_marks_ignore_hatches_and_never_auto_adopt():
    doc = study()
    multi, single = inspect(doc).values()
    assert not single.warnings and single.floors == {9} and not single.zone_proposal
    assert multi.warnings == {"BUILDING_FLOOR_CONFLICT"}
    assert multi.height_zones is None
    proposal = multi.zone_proposal
    assert [r["floors"] for r in proposal["labels"]] == [14, 14, 11, 8]
    assert len({r["evidence_id"] for r in proposal["labels"]}) == 4
    assert all(r["alignment"] == "RIGHT" for r in proposal["labels"])
    assert [r["number"] for r in proposal["numbers"]] == ["731"]
    assert len(proposal["seams"]) == 1
    short, long = proposal["cuts"]
    assert short["points"] == [[22, 20], [22, 28]]
    assert short["delta_m"] == pytest.approx([-0.001, 0.002])
    assert long["points"] == [[28, 20], [28, 30]]
    assert long["extension_m"] == pytest.approx(6)
    assert long["trim_m"] == pytest.approx(0.002)
    assert len(short["segments"]) == 2
    assert all(len(set(s["handles"])) == 2 for s in short["segments"])
    assert not proposal["alternatives"]
    assert not inspect(doc, matrix=None)[proposal["handle"]].zone_proposal


@pytest.mark.parametrize(
    ("rotation", "sx", "sy", "nested"),
    [
        (25, 0.7, 1.9, False),
        (90, -1.5, 2, False),
        (195, 2, -1.4, True),
        (45, 1, 1, True),
    ],
)
def test_reused_definition_is_attributed_by_placement_not_name(
    rotation, sx, sy, nested
):
    doc = drawing(nested=nested)
    first, _ = place(doc, 411, (-200, -300), levels=(6,) * 4, nested=nested)
    target, handle = place(
        doc, 412, (70, 330), rotation=rotation, sx=sx, sy=sy, nested=nested
    )
    other, _ = place(doc, 413, (700, 900), levels=(10, 10, 18, 15), nested=nested)
    # Additional 90-degree calibration and signed placement axes are composed once.
    reviews = inspect(doc, matrix=[0, -2, 10, 2, 0, 30, 0, 0, 1])
    assert reviews[first].floors == {6} and not reviews[first].zone_proposal
    candidate = reviews[target].zone_proposal
    assert candidate["insert"]["handle"] == handle
    assert len(candidate["insert"]["insert_path"]) == 1 + nested
    assert {m["floors"] for m in candidate["labels"]} == {14, 11, 8}
    assert {m["floors"] for m in reviews[other].zone_proposal["labels"]} == {10, 18, 15}
    length = 2 * abs(sx if nested else sy)
    assert sorted(math.dist(*b["points"]) for b in candidate["cuts"]) == pytest.approx(
        [8 * length, 10 * length]
    )
    assert len(zone_decisions.adopt(candidate, decision(candidate))["zones"]) == 3


def test_diagonal_seams_keep_the_same_direction_at_a_45_degree_tie():
    doc = drawing()
    key, _ = place(doc, 518, (0, 44), rotation=45, sx=-1)
    proposal = inspect(doc)[key].zone_proposal
    assert proposal and len(proposal["cuts"]) == 2
    assert [len(c["segments"]) for c in proposal["cuts"]] in ([1, 2], [2, 1])


@pytest.mark.parametrize(
    "issue", ["gap", "coincident", "baseline", "limit", "missing", "duplicate"]
)
def test_uncertain_or_disconnected_evidence_stays_pending(issue, monkeypatch):
    doc = drawing(broken=issue == "gap")
    target, handle = place(doc, 873, (2, 1))
    model = doc.modelspace()
    if issue == "coincident":
        model.add_blockref("Shared bays", (2, 1))
    elif issue == "baseline":
        model.add_text("11F", dxfattribs={"layer": "LEVELS"}).set_placement(
            (11, 3), (14, 3), align=TextEntityAlignment.FIT
        )
    elif issue == "limit":
        monkeypatch.setattr(cad_height_lines, "MAX_SHARED", 1)
    elif issue == "missing":
        model.delete_entity(doc.entitydb[handle])
    elif issue == "duplicate":
        place(doc, 873, (52, 21))
    review = inspect(doc)[target]
    assert review.warnings and not review.zone_proposal and not review.height_zones


def test_decision_requires_identical_edition_and_projected_evidence_after_reprocessing():
    doc = study()
    proposal = next(iter(inspect(doc).values())).zone_proposal
    handle = proposal["handle"]
    accepted = decision(proposal)
    stored = inspect(doc, [accepted], job="j2")[handle]
    assert not stored.warnings and stored.height_zones
    assert stored.zone_proposal["basis_hash"] == proposal["basis_hash"]
    assert stored.zone_proposal["evidence_id"] != proposal["evidence_id"]
    for other in [{"sid": "new"}, {"matrix": [1, 0, 2, 0, 1, 0, 0, 0, 1]}]:
        stale = inspect(doc, [accepted], **other)[handle]
        assert "BUILDING_ZONE_STALE" in stale.warnings and not stale.height_zones


def _ingest(client, project, sid, mid, decisions=()):
    profile = {
        "mapping_profile_id": mid,
        "version": mid,
        "source_version_id": sid,
        "source_kind": "dxf",
        "entries": ENTRIES,
        **({"height_zone_decisions": list(decisions)} if decisions else {}),
    }
    response = write(client, "POST", project + "/mapping-profiles", profile)
    assert response.status_code == 201, response.text
    payload = {
        "source_version_id": sid,
        "cad_mode": "instances",
        "mapping_profile_id": mid,
        "calibration_version_id": None,
    }
    job = write(client, "POST", project + "/imports", payload)
    assert job.status_code == 202, job.text
    jid = job.json()["job_id"]
    _, candidates = result(client, project, jid)
    selected = {
        c["feature"]["attributes"]["building_review"]["numbers"][0]: c
        for c in candidates
        if "building_review" in c["feature"]["attributes"]
    }
    return jid, selected


def _edit(entity):
    model = entity["height_zones"]
    return {
        "type": "set_height_zones",
        "entity_id": entity["entity_id"],
        "requirement_ids": [],
        "review_hash": model["review_hash"],
        "offsets_m": {b["boundary_id"]: b["offset_m"] for b in model["boundaries"]},
        "floor_heights_m": {z["zone_id"]: z["floor_height_m"] for z in model["zones"]},
    }


def _approve_twice(client, p, draft):
    assert draft.status_code == 201, draft.text
    cid = draft.json()["change_set_id"]
    preview = write(client, "POST", p + "/change-sets/" + cid + "/preview", None)
    assert preview.status_code == 200, preview.text
    body = {
        k: preview.json()[k]
        for k in (
            "preview_id",
            "payload_sha256",
            "candidate_sha256",
            "base_review_context_id",
        )
    }
    body["acknowledged_finding_ids"] = []
    endpoint = p + "/branches/branch_main/change-sets/" + cid + "/apply"
    key, etag = str(uuid4()), branch_info(client, p)[1]
    saved = write(client, "POST", endpoint, body, key=key, etag=etag)
    assert saved.status_code == 200, saved.text
    assert (
        write(client, "POST", endpoint, body, key=key, etag=etag).json() == saved.json()
    )
    assert (
        write(
            client, "POST", endpoint, body, etag=branch_info(client, p)[1]
        ).status_code
        == 409
    )
    return saved.json()


def test_api_older_building_projection_cache_does_not_mask_new_review(
    client, monkeypatch
):
    p = new_project(client)
    sid = upload(client, p, "cache.dxf", "image/vnd.dxf", "dxf", bytes_of(study()))[
        "source_version_id"
    ]
    with monkeypatch.context() as previous:
        previous.setattr(import_jobs, "BUILDING_REVIEW_VERSION", 3)
        # Simulate the older, evidence-only multilevel result, retaining the
        # immutable source and exactly the same parser and mapping versions.
        previous.setattr(cad_buildings, "review_zones", lambda *args: None)
        old_id, old = _ingest(client, p, sid, "mapping")
    proposal = "zone_proposal"
    assert proposal not in old["731"]["feature"]["attributes"]["building_review"]
    new_id, new = _ingest(client, p, sid, "mapping")
    assert (
        new_id != old_id
        and proposal in new["731"]["feature"]["attributes"]["building_review"]
    )
    assert _ingest(client, p, sid, "mapping")[0] == new_id
    assert old["731"] in result(client, p, old_id)[1]


def test_api_hold_assume_reimport_stale_edit_and_undo(client):
    p = new_project(client)
    sid = upload(client, p, "study.dxf", "image/vnd.dxf", "dxf", bytes_of(study()))[
        "source_version_id"
    ]

    def entities(receipt):
        return {
            e["label"]: e
            for e in client.get(p + "/scenes/" + receipt["scene_revision_id"]).json()[
                "entities"
            ]
        }

    first, candidates = _ingest(client, p, sid, "initial")
    target = candidates["731"]
    assert not target["entity"]
    proposal = target["feature"]["attributes"]["building_review"]["zone_proposal"]
    pin_mapping(client, p, sid, "initial")
    base = apply(client, p, batch(client, p, first, [candidates["732"]]))
    initial = entities(base)
    assert list(initial) == ["732동"]
    held_id, held = _ingest(client, p, sid, "held", [decision(proposal, "held")])
    pin_mapping(client, p, sid, "held")
    assert "BUILDING_ZONE_HELD" in held["731"]["warnings"]
    assert batch(client, p, held_id, [held["731"]]).status_code == 422
    assert entities(branch_info(client, p)[0]) == initial
    approved = decision(proposal)
    _, stale = _ingest(client, p, sid, "stale", [{**approved, "basis_hash": "0" * 64}])
    assert (
        not stale["731"]["entity"] and "BUILDING_ZONE_STALE" in stale["731"]["warnings"]
    )
    job, accepted = _ingest(client, p, sid, "adopted", [approved])
    pin_mapping(client, p, sid, "adopted")
    candidate = accepted["731"]
    assert candidate["feature"]["geometry"] == target["feature"]["geometry"]
    assert not candidate["entity"]["properties"]
    draft = batch(client, p, job, accepted.values())
    assert len(draft.json()["commands"]) == 1
    saved = _approve_twice(client, p, draft)
    snapshot = entities(saved)
    assert snapshot["732동"] == initial["732동"]
    before = snapshot["731동"]
    model = before["height_zones"]
    assert [z["area_m2"] for z in model["zones"]] == pytest.approx([96, 54, 56])
    member_ids = [eid for z in model["zones"] for eid in z["evidence_ids"]]
    assert len(set(member_ids)) == 4
    assert {model["proposal"]["insert"]["evidence_id"], *member_ids} <= set(
        before["evidence_ids"]
    )
    assert (
        batch(client, p, job, accepted.values()).json()["code"]
        == "SOURCE_ELEMENT_EXISTS"
    )

    edit = _edit(before)
    edge = model["boundaries"][-1]["boundary_id"]
    edit["offsets_m"][edge] = 0.5
    outside = deepcopy(edit)
    outside["offsets_m"][edge] = 50
    assert manual(client, p, [outside]).json()["code"] == "INVALID_HEIGHT_ZONES"
    changed = _approve_twice(client, p, manual(client, p, [edit]))
    moved = entities(changed)
    assert moved["732동"] == initial["732동"]
    zones = moved["731동"]["height_zones"]["zones"]
    assert [z["area_m2"] for z in zones] == pytest.approx([96, 59, 51])
    assert manual(client, p, [edit]).status_code == 409
    height = _edit(moved["731동"])
    height["floor_heights_m"][zones[0]["zone_id"]] = 3.2
    raised = apply(client, p, manual(client, p, [height]))
    assert (
        entities(raised)["731동"]["height_zones"]["zones"][0]["floor_height_m"] == 3.2
    )
    assert entities(undo(client, p, raised)) == moved
    assert entities(undo(client, p, changed)) == snapshot
    repeated = apply(client, p, manual(client, p, [edit]))
    assert entities(repeated) == moved

    # A fresh job creates new evidence UUIDs. Their source locations still
    # identify an unchanged import and must not overwrite the manual edit.
    other, rerun = _ingest(client, p, sid, "again", [approved])
    pin_mapping(client, p, sid, "again")
    assert (
        batch(client, p, other, rerun.values()).json()["code"]
        == "SOURCE_ELEMENT_EXISTS"
    )
    assert entities(branch_info(client, p)[0]) == moved
    assert entities(saved) == snapshot and entities(base) == initial
