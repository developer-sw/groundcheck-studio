"""Project-scoped observations for the matched-task evaluation."""

import json
from hashlib import sha256

from fastapi import APIRouter, Response

from . import benchmark
from .access import Actor, Document, Key, authorize, mutate
from .projects_api import Cursor, Limit
from .store import Problem, connect, read_one
from .workspace import page

router = APIRouter(prefix="/api/v1/projects/{project_id}/benchmarks")


def visible(db, p, rid, actor):
    role = authorize(db, p, actor)
    row = read_one(db, "benchmark_trials", "id", p, rid)
    if row["actor"] != actor and role not in ("owner", "reviewer"):
        raise Problem(
            403,
            "BENCHMARK_PRIVATE",
            "Only the participant or study coordinator can read this run.",
        )
    return row


@router.post("", status_code=201)
def start(project_id: str, actor: Actor, key: Key, doc: Document):
    return mutate(
        project_id,
        actor,
        key,
        "benchmark_start",
        doc.root,
        lambda db: benchmark.start(db, project_id, actor, doc.root),
        roles=benchmark.ROLES,
    )


@router.get("")
def history(project_id: str, actor: Actor, limit: Limit = 30, cursor: Cursor = None):
    with connect() as db:
        role = authorize(db, project_id, actor)
        after = visible(db, project_id, cursor, actor)["sequence"] if cursor else None
        rows = db.execute(
            """SELECT t.id AS run_id,t.started_at,t.plan->>'participant' AS participant,
            t.plan->>'method' AS method,t.plan->>'cohort' AS cohort,t.protocol->>'label' AS label,
            t.pair_id,t.period,coalesce(r.document->>'status','running') AS status
            FROM benchmark_trials t LEFT JOIN benchmark_results r ON (r.project_id,r.run_id)=(t.project_id,t.id)
            WHERE t.project_id=%s AND (%s OR t.actor=%s) AND (%s::bigint IS NULL OR t.sequence<%s)
            ORDER BY t.sequence DESC LIMIT %s""",
            (project_id, role in ("owner", "reviewer"), actor, after, after, limit + 1),
        )
        comparison = db.execute(
            """SELECT t.protocol->>'protocol_sha256' AS protocol_sha256,
            t.protocol->>'label' AS dataset_label, t.plan->>'cohort' AS cohort,t.plan->>'method' AS method,
            count(*) AS samples, count(*) FILTER (WHERE r.document->>'status'='discontinued') AS discontinued,
            percentile_cont(0.5) WITHIN GROUP (ORDER BY (r.document->>'elapsed_ms')::double precision)
                FILTER (WHERE r.document->>'status'='completed') AS median_completed_ms
            FROM benchmark_trials t JOIN benchmark_results r ON (r.project_id,r.run_id)=(t.project_id,t.id)
            WHERE t.project_id=%s AND (%s OR t.actor=%s)
            AND t.protocol->>'edition'<>'gc16-v2'
            GROUP BY 1,2,3,4 ORDER BY 2,3,4""",
            (project_id, role in ("owner", "reviewer"), actor),
        )
        return dict(
            **page(
                [dict(r, started_at=r["started_at"].isoformat()) for r in rows],
                limit,
                "run_id",
            ),
            groups=comparison.fetchall(),
        )


@router.get("/{run_id}")
def run(project_id: str, run_id: str, actor: Actor):
    with connect() as db:
        visible(db, project_id, run_id, actor)
        return benchmark.detail(db, project_id, run_id)


@router.get("/{run_id}/raw")
def raw(project_id: str, run_id: str, actor: Actor):
    with connect() as db:
        row = visible(db, project_id, run_id, actor)
        if row["protocol"]["edition"] == "gc16-v2":
            if authorize(db, project_id, actor) not in ("owner", "reviewer"):
                raise Problem(
                    403, "BENCHMARK_COORDINATOR", "진행자만 결과를 저장할 수 있습니다."
                )
            if not benchmark.pair_closed(db, row):
                raise Problem(
                    409, "BENCHMARK_BLINDED", "비교 쌍이 아직 종료되지 않았습니다."
                )
        data = benchmark.detail(db, project_id, run_id, export=True)
    return Response(
        json.dumps(data, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="benchmark-{data["run_id"]}.json"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/{run_id}/files/{filename}")
def source(project_id: str, run_id: str, filename: str, actor: Actor):
    with connect() as db:
        row = visible(db, project_id, run_id, actor)
        pin = next((f for f in row["protocol"]["files"] if f["name"] == filename), None)
        if not pin:
            raise Problem(404, "NOT_FOUND", "File is not in the pinned protocol.")
        data = db.execute(
            "SELECT content FROM benchmark_files WHERE sha256=%s", (pin["sha256"],)
        ).fetchone()["content"]
        if sha256(data).hexdigest() != pin["sha256"]:
            raise Problem(
                503, "BENCHMARK_INTEGRITY", "Pinned source failed the integrity check."
            )
        return Response(
            bytes(data),
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f'attachment; filename="{pin["name"]}"',
                "Cache-Control": "no-store",
                "ETag": '"' + pin["sha256"] + '"',
            },
        )


@router.post("/{run_id}/observations", status_code=201)
def observation(project_id: str, run_id: str, actor: Actor, key: Key, doc: Document):
    return mutate(
        project_id,
        actor,
        key,
        "benchmark_observe",
        {"id": run_id, "observation": doc.root},
        lambda db: benchmark.observe(db, project_id, run_id, actor, doc.root),
        roles=benchmark.ROLES,
    )


@router.post("/{run_id}/finish")
def finish(project_id: str, run_id: str, actor: Actor, key: Key, doc: Document):
    return mutate(
        project_id,
        actor,
        key,
        "benchmark_finish",
        {"id": run_id, "finish": doc.root},
        lambda db: benchmark.finish(db, project_id, run_id, actor, doc.root),
        roles=benchmark.ROLES,
    )
