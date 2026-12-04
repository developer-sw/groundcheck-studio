"""Project initialization and owner-managed workspace settings."""

import json
from math import dist
from uuid import uuid4

from psycopg.types.json import Jsonb

from .access import authorize
from .store import ROOT, Problem, checked, digest, seed_bundle


def register_account(db, actor):
    db.execute("INSERT INTO accounts(user_id) VALUES (%s) ON CONFLICT DO NOTHING", (actor,))


def page(items, limit, id_field):
    return {
        "items": items[:limit],
        "next_cursor": items[limit - 1][id_field] if len(items) > limit else None,
    }


def project_name(value):
    if not value.strip():
        raise Problem(422, "INVALID_INPUT", "Project name must contain visible text.")
    return value.strip()


def starter_bundle(project):
    """Copy the public synthetic catalog sources, without copying the demo site's design."""
    bundle = json.loads((ROOT / "fixtures/demo_bundle.json").read_text(encoding="utf8"))
    bundle["project"] = project
    pid = project["project_id"]
    context = {"review_context_id": str(uuid4()), "project_id": pid}
    for key, field in (
        ("scene", "scene_revision_id"),
        ("requirement_set", "requirement_set_version_id"),
        ("rule_pack", "rule_pack_version_id"),
        ("catalog", "catalog_version_id"),
        ("analysis_profile", "analysis_profile_version_id"),
        ("source_manifest", "source_manifest_version_id"),
    ):
        context[field] = str(uuid4())
        bundle[key].update(project_id=pid, **{field: context[field]})
    bundle["review_context"] = context
    frame = str(uuid4())
    bundle["frame"].update(
        frame_version_id=frame, origin_note="현장 원점 미정", status="needs_review",
        north_rotation_deg=None, vertical_datum=None, georeference_crs=None,
    )
    bundle["requirement_set"]["requirements"] = []
    bundle["rule_pack"].update(label="초기 규칙 묶음", rules=[])
    bundle["analysis_profile"].update(
        enabled_analyzers=[], timezone="UTC",
        assumptions=["현장 시간대 미확인. 분석이 비활성화된 초기 프로필은 UTC를 사용합니다."],
    )
    bundle["source_manifest"].update(frame_version_id=frame, mapping_profile_versions=[])
    for source in bundle["sources"]:
        source["project_id"] = pid

    # Adjacent footprint edges of the fixture's rectangular facility are 5 m and 3 m.
    site = bundle["scene"]
    facility = next(e for e in site["entities"] if e["entity_id"] == "facility_001")
    ring = facility["geometry"]["rings"][0]
    bundle["catalog"]["items"].append(
        {
            "catalog_item_id": "catalog_facility_demo",
            "name": "합성 휴게시설",
            "kind": "facility",
            "properties": [
                {
                    "key": key,
                    "value": dimension,
                    "unit": "m",
                    "state": "assumed",
                    "evidence_ids": facility["evidence_ids"],
                }
                for key, dimension in (
                    ("length_m", dist(ring[0], ring[1])),
                    ("width_m", dist(ring[1], ring[2])),
                )
            ],
            "evidence_ids": facility["evidence_ids"],
            "mesh_asset_id": None,
        }
    )
    site.update(entities=[], frame_version_id=frame, synthetic=True)
    bundle["branch"].update(
        project_id=pid,
        name="기본안",
        head_revision_id=context["scene_revision_id"],
        active_review_context_id=context["review_context_id"],
    )
    return bundle


def create_project(db, actor, key, body):
    checked("CreateProject", body)
    register_account(db, actor)
    # Two concurrent creations by the same account deduplicate before choosing a project ID.
    db.execute("SELECT user_id FROM accounts WHERE user_id=%s FOR UPDATE", (actor,))
    fingerprint = digest(body)
    prior = db.execute(
        "SELECT * FROM project_creations WHERE actor=%s AND key=%s", (actor, key)
    ).fetchone()
    if prior:
        authorize(db, prior["project_id"], actor)
        if prior["request_sha256"] != fingerprint:
            raise Problem(
                409,
                "IDEMPOTENCY_PAYLOAD_MISMATCH",
                "Key already identifies a different project request.",
            )
        return prior["response"]
    project = checked(
        "Project",
        {**body, "name": project_name(body["name"]), "project_id": str(uuid4()), "archived": False},
    )
    if not seed_bundle(db, starter_bundle(project), members=[(actor, "owner")]):
        raise Problem(409, "PROJECT_ID_CONFLICT", "Retry the creation with the same key.")
    db.execute(
        "INSERT INTO project_creations(actor,key,request_sha256,project_id,response) VALUES (%s,%s,%s,%s,%s)",
        (actor, key, fingerprint, project["project_id"], Jsonb(project)),
    )
    return project


def update_project(db, project, body):
    checked("UpdateProject", body)
    patch = dict(body)
    if "name" in patch:
        patch["name"] = project_name(patch["name"])
    result = db.execute(
        "UPDATE projects SET document=document || %s WHERE project_id=%s RETURNING document",
        (Jsonb(patch), project),
    ).fetchone()
    return checked("Project", result["document"])


def set_member(db, project, user, body):
    checked("SetMember", body)
    member = checked("Member", {"user_id": user, "role": body["role"]})
    if not db.execute("SELECT 1 FROM accounts WHERE user_id=%s", (user,)).fetchone():
        raise Problem(404, "ACCOUNT_NOT_FOUND", "Choose an existing account.")
    owners = db.execute(
        "SELECT user_id FROM memberships WHERE project_id=%s AND role='owner'", (project,)
    ).fetchall()
    if owners == [{"user_id": user}] and member["role"] != "owner":
        raise Problem(409, "LAST_OWNER", "Keep at least one project owner.")
    db.execute(
        """INSERT INTO memberships(project_id,user_id,role) VALUES (%s,%s,%s)
           ON CONFLICT (project_id,user_id) DO UPDATE SET role=excluded.role""",
        (project, user, member["role"]),
    )
    return member
