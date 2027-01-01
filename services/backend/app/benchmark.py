"""Sealed two-period field-study protocol and independent response scoring."""

import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from functools import cache
from hashlib import sha256
from uuid import uuid4

from psycopg.types.json import Jsonb

from .foundation_refs import now
from .store import ROOT, Problem, checked, digest, read_one

PACK = ROOT / "fixtures" / "benchmark-v1"
ROLES = ("owner", "editor", "reviewer")
PHASES = ("setup", "analysis", "review", "report", "provider_wait")
ALLOWED_LOCATORS = {
    "brief.pdf": [f"p1:R{i}" for i in range(1, 7)],
    "plan.dxf": ["PATH", "TREE", "BENCH"],
    "asbuilt.dxf": ["PATH", "TREE", "BENCH"],
    "ledger.csv": ["row2", "row3", "row4"],
}


def invalid(message):
    raise Problem(422, "BENCHMARK_INPUT", message)


@cache
def pack(variant, edition="at47-v1"):
    folder = PACK / variant
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    task_dir = PACK if edition == "at47-v1" else PACK.with_name("benchmark-v2")
    tasks = json.loads((task_dir / "tasks.json").read_text(encoding="utf-8"))
    key = json.loads((PACK / "scoring-key.json").read_text(encoding="utf-8"))[variant]
    files = {name: (folder / name).read_bytes() for name in ALLOWED_LOCATORS}
    if {name: sha256(data).hexdigest() for name, data in files.items()} != manifest[
        "files"
    ]:
        raise Problem(
            503,
            "BENCHMARK_INTEGRITY",
            "The authored input bytes differ from the sealed manifest.",
        )
    protocol = dict(
        edition=edition,
        dataset=variant,
        label=manifest["label"],
        tasks=tasks,
        dataset_sha256=digest(manifest["files"]),
        answer_sha256=digest(key),
        files=[
            dict(name=name, sha256=hash_, locators=ALLOWED_LOCATORS[name])
            for name, hash_ in manifest["files"].items()
        ],
    )
    protocol["protocol_sha256"] = digest(protocol)
    return protocol, key, files


def assigned_sequence(code, seed):
    """Deterministic role-stratified blocks, compatible with the offline roster."""
    if (
        not re.fullmatch(r"[DS](?:0[0-9]{2}|100)", code)
        or code[1:] == "000"
        or seed is None
    ):
        invalid("진행표의 배정 번호와 참여 코드를 확인하세요.")
    index = int(code[1:]) - 1
    state = (
        seed + 0x9E3779B9 * (index // 4 + 1) + (0x7F4A7C15 if code[0] == "S" else 0)
    ) & 0xFFFFFFFF
    orders = ["east_standard", "west_studio", "west_standard", "east_studio"]
    for j in (3, 2, 1):
        state = (1664525 * state + 1013904223) & 0xFFFFFFFF
        slot = (state * (j + 1)) >> 32
        orders[j], orders[slot] = orders[slot], orders[j]
    return orders[index % 4]


def start(db, project, actor, body):
    plan = checked("CreateBenchmark", body)
    if not all(plan[k].strip() for k in ("participant", "tools", "skill")):
        invalid("Record the participant code, tools with versions, and experience.")
    edition = plan.get("edition", "at47-v1")
    if edition == "gc16-v2":
        if (
            assigned_sequence(plan["participant"], plan.get("allocation_seed"))
            != plan["sequence"]
        ):
            invalid("진행표와 배정 순서가 일치하지 않습니다.")
    elif "allocation_seed" in plan:
        invalid("배정 번호는 gc16-v2 전용입니다.")
    period = plan["period"]
    # mutate serializes starts on the project row. Do not mix trials with different exposure.
    if db.execute(
        """SELECT 1 FROM benchmark_trials WHERE project_id=%s AND pair_id<>%s
           AND (%s OR protocol->>'edition'='gc16-v2') LIMIT 1""",
        (project, plan["pair_id"], edition == "gc16-v2"),
    ).fetchone():
        invalid("새 비교 쌍은 별도 프로젝트에서 시작하세요.")
    first = db.execute(
        "SELECT * FROM benchmark_trials WHERE project_id=%s AND pair_id=%s AND period=1",
        (project, plan["pair_id"]),
    ).fetchone()
    if period == 1 and first:
        raise Problem(409, "BENCHMARK_PERIOD", "This pair already has a first period.")
    if period == 2:
        if (
            not first
            or first["actor"] != actor
            or first["protocol"]["edition"] != edition
            or first["plan"].get("allocation_seed") != plan.get("allocation_seed")
            or any(
                first["plan"][k] != plan[k]
                for k in ("sequence", "participant", "cohort", "skill")
            )
        ):
            invalid(
                "The second period must continue the same participant, sequence and cohort."
            )
        end = db.execute(
            "SELECT document FROM benchmark_results WHERE project_id=%s AND run_id=%s",
            (project, first["id"]),
        ).fetchone()
        if not end or (
            edition == "gc16-v2" and end["document"]["status"] == "discontinued"
        ):
            invalid("Finish or discontinue the first period before opening the second.")
        if db.execute(
            "SELECT 1 FROM benchmark_trials WHERE project_id=%s AND pair_id=%s AND period=2",
            (project, plan["pair_id"]),
        ).fetchone():
            raise Problem(
                409, "BENCHMARK_PERIOD", "This pair already has a second period."
            )
    first_set, first_method = plan["sequence"].split("_")
    variant = first_set if period == 1 else ("east" if first_set == "west" else "west")
    method = (
        first_method
        if period == 1
        else ("studio" if first_method == "standard" else "standard")
    )
    protocol, key, files = pack(variant, edition)
    for f in protocol["files"]:
        db.execute(
            "INSERT INTO benchmark_files VALUES (%s,%s) ON CONFLICT DO NOTHING",
            (f["sha256"], files[f["name"]]),
        )
    rid, stamp = str(uuid4()), now()
    plan = {**plan, "method": method}
    db.execute(
        """INSERT INTO benchmark_trials(project_id,id,actor,pair_id,period,plan,protocol,answer_key,started_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            project,
            rid,
            actor,
            plan["pair_id"],
            period,
            Jsonb(plan),
            Jsonb(protocol),
            Jsonb(key),
            stamp,
        ),
    )
    return detail(db, project, rid)


def pair_closed(db, row):
    return bool(
        db.execute(
            """SELECT 1 FROM benchmark_trials t JOIN benchmark_results r
           ON (r.project_id,r.run_id)=(t.project_id,t.id)
           WHERE t.project_id=%s AND t.pair_id=%s
           AND (t.period=2 OR r.document->>'status'='discontinued')""",
            (row["project_id"], row["pair_id"]),
        ).fetchone()
    )


def detail(db, p, rid, *, export=False):
    row = read_one(db, "benchmark_trials", "id", p, rid)
    result = db.execute(
        "SELECT document FROM benchmark_results WHERE project_id=%s AND run_id=%s",
        (p, rid),
    ).fetchone()
    observations = [
        r["document"]
        for r in db.execute(
            "SELECT document FROM benchmark_observations WHERE project_id=%s AND run_id=%s ORDER BY sequence",
            (p, rid),
        )
    ]
    # Also redact the response persisted by the idempotency layer.
    closure = {}
    if row["protocol"]["edition"] == "gc16-v2" and result and not export:
        closure = {
            "sealed_status": result["document"]["status"],
            "pair_closed": pair_closed(db, row),
        }
        result = None
        observations = []
    return checked(
        "BenchmarkRun",
        dict(
            project_id=p,
            run_id=rid,
            actor=row["actor"],
            started_at=row["started_at"].isoformat(),
            plan=row["plan"],
            protocol=row["protocol"],
            observations=observations,
            result=result["document"] if result else None,
            **closure,
        ),
    )


def participant(db, p, rid, actor):
    row = read_one(db, "benchmark_trials", "id", p, rid)
    if row["actor"] != actor:
        raise Problem(
            403,
            "BENCHMARK_PARTICIPANT",
            "Only the recorded participant can submit this period.",
        )
    if db.execute(
        "SELECT 1 FROM benchmark_results WHERE project_id=%s AND run_id=%s", (p, rid)
    ).fetchone():
        raise Problem(409, "BENCHMARK_SEALED", "This period is already sealed.")
    return row


def timestamp(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def observe(db, p, rid, actor, body):
    row = participant(db, p, rid, actor)
    raw = checked("CreateBenchmarkObservation", body)
    if row["protocol"]["edition"] == "gc16-v2" and (
        raw["ai_mode"] != "none" or raw["ai_job_ids"]
    ):
        invalid("오프라인 실험에서는 AI를 사용하지 않습니다.")
    task = next(t for t in row["protocol"]["tasks"] if t["task"] == raw["task"])
    expected = {x["key"] for x in task["items"]}
    keys = [a["key"] for a in raw["answers"]]
    if set(keys) - expected or len(keys) != len(set(keys)):
        invalid("Use unique response items from this task.")
    if raw["status"] == "completed" and (
        set(keys) != expected or (task["task"] == "D" and not raw["report"].strip())
    ):
        invalid("Answer each task item and include the report for task D.")
    if raw["status"] != "completed" and not raw["note"].strip():
        invalid("Describe the failure or interruption.")
    locators = {
        f["name"] + "#" + loc for f in row["protocol"]["files"] for loc in f["locators"]
    }
    for a in raw["answers"]:
        if set(a["sources"]) - locators or (
            a["finding"] == "unknown" and a["value"] is not None
        ):
            invalid("Check citations and leave unknown numeric values empty.")
    start_at, end_at = timestamp(raw["started_at"]), timestamp(raw["ended_at"])
    if start_at < row["started_at"] or end_at < start_at or end_at > datetime.now(UTC):
        invalid("Use observed timestamps within this run.")
    phases = raw["phase_ms"]
    if (
        sum(v for v in phases.values() if v is not None)
        > round((end_at - start_at).total_seconds() * 1000) + 2
    ):
        invalid("Non-overlapping phase durations exceed the task interval.")
    last = db.execute(
        "SELECT document FROM benchmark_observations WHERE project_id=%s AND run_id=%s ORDER BY sequence DESC LIMIT 1",
        (p, rid),
    ).fetchone()
    if last and start_at < timestamp(last["document"]["ended_at"]):
        invalid("Record each task interval once, in execution order.")
    usage = []
    for job in raw["ai_job_ids"]:
        ledger = db.execute(
            """SELECT provider,actual_model,state,cost_usd,usage,started_at
            FROM ai_usage_runs WHERE project_id=%s AND job_id=%s""",
            (p, job),
        ).fetchone()
        if not ledger or not start_at <= ledger["started_at"] <= end_at:
            invalid("Choose AI calls from this project and task interval.")
        counts = ledger["usage"] or {}
        usage.append(
            dict(
                job_id=job,
                provider=ledger["provider"],
                model=ledger["actual_model"],
                accounting_state=ledger["state"],
                cost_usd=str(ledger["cost_usd"])
                if ledger["cost_usd"] is not None
                else None,
                input_tokens=counts.get("input_tokens"),
                output_tokens=counts.get("output_tokens"),
            )
        )
    if bool(usage) != (raw["ai_mode"] == "live"):
        invalid("Live calls must reference the recorded provider ledger entries.")
    value = dict(**raw, usage=usage, observation_id=str(uuid4()), recorded_at=now())
    db.execute(
        "INSERT INTO benchmark_observations(project_id,run_id,id,document) VALUES (%s,%s,%s,%s)",
        (p, rid, value["observation_id"], Jsonb(value)),
    )
    return value


def ratio(a, b):
    return round(a / b, 6) if b else None


def grade(protocol, key, obs):
    # Resolve the last observed attempt per task. Earlier failures and their time remain in raw data.
    latest = {o["task"]: o for o in obs}
    answers = {
        a["key"]: a
        for o in latest.values()
        if o["status"] == "completed"
        for a in o["answers"]
    }
    tp = fp = fn = correct = cited = unknown = 0
    errors = {}
    for item, expected in key.items():
        a = answers.get(item)
        mismatch = bool(a and a["finding"] == "mismatch")
        target = expected["finding"] == "mismatch"
        tp += mismatch and target
        fp += mismatch and not target
        fn += not mismatch and target
        if a:
            correct += a["finding"] == expected["finding"]
            cited += set(a["sources"]) == set(expected["sources"])
            unknown += (
                a["finding"] == expected["finding"] == "unknown" and a["value"] is None
            )
            if a["value"] is not None and expected["value"] is not None:
                errors[item] = format(
                    abs(Decimal(a["value"]) - Decimal(expected["value"])), "f"
                )
    return dict(
        tp=tp,
        fp=fp,
        fn=fn,
        precision=ratio(tp, tp + fp),
        recall=ratio(tp, tp + fn),
        scored_items=len(key),
        answered_items=len(answers),
        correct_findings=correct,
        exact_evidence=cited,
        evidence_rate=ratio(cited, len(key)),
        unknown_correct=unknown,
        unknown_expected=sum(v["finding"] == "unknown" for v in key.values()),
        absolute_errors=errors,
        area_error_m2=errors.get("area"),
        cost_error_krw=errors.get("cost"),
        failures=sum(o["status"] == "failed" for o in obs),
        interruptions=sum(o["status"] == "interrupted" for o in obs),
        retries=len(obs) - len(latest),
        phase_ms={
            k: sum(o["phase_ms"][k] for o in obs)
            if obs and all(o["phase_ms"][k] is not None for o in obs)
            else None
            for k in PHASES
        },
        actions=sum(o["actions"] for o in obs)
        if obs and all(o["actions"] is not None for o in obs)
        else None,
    )


def finish(db, p, rid, actor, body):
    row = participant(db, p, rid, actor)
    request = checked("FinishBenchmark", body)
    run = detail(db, p, rid)
    latest = {o["task"]: o["status"] for o in run["observations"]}
    if request["status"] == "completed" and (
        set(latest) != set("ABCD") or set(latest.values()) != {"completed"}
    ):
        invalid("Finish each of the four tasks, or record discontinuation.")
    if request["status"] == "discontinued" and not request["reason"].strip():
        invalid("A discontinued trial needs a reason.")
    end = now()
    result = dict(
        **request,
        finished_at=end,
        elapsed_ms=round((timestamp(end) - row["started_at"]).total_seconds() * 1000),
        score=grade(row["protocol"], row["answer_key"], run["observations"]),
        observations_sha256=digest(run["observations"]),
    )
    db.execute(
        "INSERT INTO benchmark_results VALUES (%s,%s,%s)", (p, rid, Jsonb(result))
    )
    return detail(db, p, rid)
