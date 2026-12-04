from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from uuid import uuid4

from psycopg.types.json import Jsonb

from services.backend.app.store import connect
from services.backend.tests.test_scene_flow import BUNDLE


PROJECTS = "/api/v1/projects"
DEMO = PROJECTS + "/project_demo"
CREATE = {"name": "새 조경 계획", "data_policy": "external_ai_disabled"}


def write(session, method, path, body, actor="local-editor", key=None, etag=None):
    headers = {"Authorization": "Bearer " + actor, "Idempotency-Key": key or str(uuid4())}
    if etag is not None:
        headers["If-Match"] = etag
    return session.request(method, path, headers=headers, json=body)


def state(session, path):
    branch = session.get(path + "/branches/branch_main")
    assert branch.status_code == 200, branch.text
    ctx = session.get(path + "/contexts/" + branch.json()["active_review_context_id"]).json()
    body = {k: v for k, v in ctx.items() if k not in ("project_id", "review_context_id")}
    return {**body, "base_review_context_id": ctx["review_context_id"]}, branch.headers["etag"]


def test_project_initialization_and_parallel_replay(client):
    key = str(uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(lambda _: write(client, "POST", PROJECTS, CREATE, key=key), range(2))
        )
    assert [r.status_code for r in results] == [201, 201], [r.text for r in results]
    project = results[0].json()
    assert results[1].json() == project
    assert (
        write(client, "POST", PROJECTS, {**CREATE, "name": "다른 요청"}, key=key).status_code == 409
    )
    path = PROJECTS + "/" + project["project_id"]
    assert client.get(path + "/members").json()["items"] == [
        {"user_id": "local-editor", "role": "owner"}
    ]
    reader = {"Authorization": "Bearer local-viewer"}
    assert client.get(path, headers=reader).status_code == 403
    assert client.get(PROJECTS, headers=reader).json()["items"] == [BUNDLE["project"]]
    first = client.get(PROJECTS, params={"limit": 1}).json()
    second = client.get(PROJECTS, params={"limit": 1, "cursor": first["next_cursor"]}).json()
    assert {page["items"][0]["project_id"] for page in [first, second]} == {
        project["project_id"],
        "project_demo",
    }
    assert second["next_cursor"] is None
    context, etag = state(client, path)
    assert etag == '"1"'
    initial = client.get(path + "/scenes/" + context["scene_revision_id"]).json()
    assert initial["entities"] == [] and initial["parent_revision_id"] is None
    catalog = client.get(path + "/catalogs/" + context["catalog_version_id"]).json()
    assert [item["kind"] for item in catalog["items"]] == ["tree", "facility"]
    for item in catalog["items"]:
        anchor = client.get(path + "/evidence/" + item["evidence_ids"][0]).json()
        source = client.get(path + "/sources/" + anchor["source_version_id"]).json()
        assert source["project_id"] == project["project_id"] and source["synthetic"] is True
    assert [v["value"] for v in catalog["items"][1]["properties"]] == [5, 3]
    with connect() as db:
        frame = db.execute(
            "SELECT document FROM frames WHERE project_id=%s", (project["project_id"],)
        ).fetchone()["document"]
        assert frame["status"] == "needs_review" and frame["georeference_crs"] is None
        profile = db.execute(
            "SELECT document FROM analysis_profiles WHERE project_id=%s", (project["project_id"],)
        ).fetchone()["document"]
        assert profile["timezone"] == "UTC" and profile["enabled_analyzers"] == []
        assert profile["assumptions"] and frame["north_rotation_deg"] is None
        assert (
            db.execute(
                "SELECT document FROM requirement_sets WHERE project_id=%s",
                (project["project_id"],),
            ).fetchone()["document"]["requirements"]
            == []
        )


def test_membership_management(client):
    path = PROJECTS + "/" + write(client, "POST", PROJECTS, CREATE).json()["project_id"]
    member = path + "/members/"
    assert client.get(path + "/membership").json()["role"] == "owner"
    assert (
        write(client, "PUT", member + "local-editor", {"role": "viewer"}).json()["code"]
        == "LAST_OWNER"
    )
    assert write(client, "PUT", member + "unregistered", {"role": "editor"}).status_code == 404
    renamed = write(client, "PATCH", path, {"name": "새 이름", "data_policy": "synthetic_only"})
    assert (
        renamed.json()["name"] == "새 이름"
        and client.get(path).json()["data_policy"] == "synthetic_only"
    )
    for role in ("viewer", "reviewer", "editor"):
        who = "local-viewer"
        assert write(client, "PUT", member + who, {"role": role}).json()["role"] == role
        assert (
            client.get(path + "/membership", headers={"Authorization": "Bearer " + who}).json()[
                "role"
            ]
            == role
        )
        assert write(client, "PATCH", path, {"name": "forbidden"}, who).status_code == 403
        assert write(client, "PUT", member + who, {"role": "owner"}, who).status_code == 403
        catalog_id = state(client, path)[0]["catalog_version_id"]
        catalog = client.get(path + "/catalogs/" + catalog_id).json()
        catalog["catalog_version_id"] = str(uuid4())
        assert write(client, "POST", path + "/catalogs", catalog, who).status_code == (
            201 if role == "editor" else 403
        )
    assert write(client, "PUT", member + who, {"role": "owner"}).status_code == 200
    assert write(client, "PUT", member + "local-editor", {"role": "viewer"}, who).status_code == 200
    assert write(client, "PATCH", path, {"name": "forbidden"}).status_code == 403


def test_catalog_snapshot_activation_and_bounds(client):
    base, etag = state(client, DEMO)
    catalogs = DEMO + "/catalogs"
    activate = DEMO + "/branches/branch_main/context"
    old = client.get(catalogs + "/" + base["catalog_version_id"]).json()
    new = deepcopy(old)
    new["catalog_version_id"] = "catalog_2"
    new["items"][0]["name"] = "새 합성 교목"
    assert write(client, "POST", catalogs, {**new, "project_id": "elsewhere"}).status_code == 422
    missing_source = deepcopy(new)
    missing_source["items"][0]["evidence_ids"] = ["foreign_evidence"]
    assert write(client, "POST", catalogs, missing_source).status_code == 422
    assert write(client, "POST", catalogs, new).json() == new
    assert write(client, "POST", catalogs, new).status_code == 409
    assert state(client, DEMO) == (base, etag)
    body = {**base, "catalog_version_id": new["catalog_version_id"]}
    assert write(client, "PUT", activate, body).status_code == 428
    assert (
        write(
            client, "PUT", activate, {**body, "base_review_context_id": "different"}, etag=etag
        ).status_code
        == 409
    )
    key = str(uuid4())
    saved = write(client, "PUT", activate, body, etag=etag, key=key)
    assert saved.status_code == 200, saved.text
    assert (
        saved.json()["head_revision_id"] == base["scene_revision_id"]
        and saved.headers["etag"] == '"2"'
    )
    assert saved.json()["active_review_context_id"] != base["base_review_context_id"]
    assert write(client, "PUT", activate, body, etag=etag, key=key).json() == saved.json()
    assert write(client, "PUT", activate, body, etag=etag).status_code == 412
    assert client.get(catalogs + "/" + old["catalog_version_id"]).json() == old
    previous = client.get(DEMO + "/contexts/" + base["base_review_context_id"]).json()
    assert previous["catalog_version_id"] == old["catalog_version_id"]
    after, etag = state(client, DEMO)
    assert after["catalog_version_id"] == new["catalog_version_id"]
    empty = {**new, "catalog_version_id": "empty", "items": []}
    assert write(client, "POST", catalogs, empty).status_code == 201
    assert (
        write(client, "PUT", activate, {**after, "catalog_version_id": "empty"}, etag=etag).json()[
            "code"
        ]
        == "CATALOG_ITEM_IN_USE"
    )
    assert state(client, DEMO) == (after, etag)


def test_criteria_only_transition_and_validation(client):
    initial, etag = state(client, DEMO)
    requirements = deepcopy(BUNDLE["requirement_set"])
    requirements["requirement_set_version_id"] = "new_requirements"
    requirements["requirements"][0]["values"][0]["value"] = 1.8
    rules = deepcopy(BUNDLE["rule_pack"])
    rules["rule_pack_version_id"] = "new_rules"
    rules["rules"][0]["parameters"][0]["value"] = 1.8
    # Stand in for future verified requirement/rule producers, pin to the same base scene.
    with connect() as db:
        db.execute(
            "INSERT INTO requirement_sets VALUES ('project_demo','new_requirements',%s)",
            (Jsonb(requirements),),
        )
        db.execute("INSERT INTO rule_packs VALUES ('project_demo','new_rules',%s)", (Jsonb(rules),))
    path = DEMO + "/branches/branch_main/context"
    changed = {**initial, "requirement_set_version_id": "new_requirements"}
    assert (
        write(client, "PUT", path, changed, etag=etag).json()["code"] == "REQUIREMENT_RULE_MISMATCH"
    )
    result = write(client, "PUT", path, {**changed, "rule_pack_version_id": "new_rules"}, etag=etag)
    assert result.status_code == 200, result.text
    assert result.json()["head_revision_id"] == initial["scene_revision_id"]
    assert state(client, DEMO)[0]["requirement_set_version_id"] == "new_requirements"
