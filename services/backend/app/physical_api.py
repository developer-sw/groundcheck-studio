"""Immutable physical analysis settings and project/branch-scoped computations."""

from fastapi import APIRouter

from . import physical_profiles, spatial_jobs
from .access import Actor, Document, Key, mutate
from .projects_api import Cursor, Limit, version_document
from .spatial_api import history, result, start

router = APIRouter(prefix="/api/v1/projects/{project_id}")


@router.post("/analysis-profiles", status_code=201)
def register(project_id: str, actor: Actor, key: Key, doc: Document):
    return mutate(
        project_id,
        actor,
        key,
        "create_analysis_profile",
        doc.root,
        lambda db: physical_profiles.register(db, project_id, doc.root),
        roles=("editor", "owner"),
    )


@router.get("/analysis-profiles/{analysis_profile_version_id}")
def profile(project_id: str, analysis_profile_version_id: str, actor: Actor):
    return version_document(
        project_id,
        actor,
        "analysis_profiles",
        analysis_profile_version_id,
        "AnalysisProfile",
    )


@router.post("/analyses", status_code=202)
def enqueue(project_id: str, actor: Actor, key: Key, doc: Document):
    return start(project_id, actor, key, doc, spatial_jobs.PHYSICAL)


@router.get("/analyses")
def runs(
    project_id: str,
    actor: Actor,
    branch_id: str = "branch_main",
    limit: Limit = 50,
    cursor: Cursor = None,
):
    return history(project_id, actor, spatial_jobs.PHYSICAL, branch_id, cursor, limit)


@router.get("/analyses/{analysis_run_id}")
def analysis(project_id: str, analysis_run_id: str, actor: Actor):
    return result(project_id, actor, analysis_run_id, spatial_jobs.PHYSICAL)
