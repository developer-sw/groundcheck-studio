"""GC16 rehearsal using only the preassigned automation roster and downloaded inputs."""

import argparse
import json
import time
from importlib import import_module
from pathlib import Path
from uuid import uuid4

tools = import_module("run-task-benchmark")


def save(file, obj):
    file.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--roster", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    roster = json.loads(args.roster.read_text(encoding="utf8"))
    if roster["cohort"] != "automation" or not all(
        s["state"] == "unused" for s in roster["slots"]
    ):
        parser.error("Only a fresh automation allocation may be used.")
    root = args.output
    root.mkdir(parents=True)
    save(root / "allocation.json", roster)
    studio = tools.Studio(
        f"http://127.0.0.1:{args.port}", root / "transport-errors.jsonl"
    )
    trials = []
    timings = []
    for slot in roster["slots"]:
        project = studio.call(
            "POST",
            "/projects",
            {"name": "교차 예행 " + slot["code"], "data_policy": "synthetic_only"},
        )
        path = "/projects/" + project["project_id"]
        pair = str(uuid4())
        ids = []
        slot.update(
            state="started",
            prior_answers_seen=False,
            feedback_before_finish=False,
            answer_help=False,
        )
        save(root / "roster.json", roster)
        for period in [1, 2]:
            standard = slot["sequence"].endswith("standard") == (period == 1)
            description = (
                f"Excel COM + pdfplumber {tools.pdfplumber.__version__} + ezdxf {tools.ezdxf.__version__}"
                if standard
                else "Studio HTTP E04 evidence PDF/DXF/CSV"
            )
            start = time.perf_counter()
            calls = studio.calls
            run = studio.call(
                "POST",
                path + "/benchmarks",
                {
                    "pair_id": pair,
                    "period": period,
                    "sequence": slot["sequence"],
                    "participant": slot["code"],
                    "skill": "fixture-aware scripted tools",
                    "cohort": "automation",
                    "tools": description,
                    "edition": "gc16-v2",
                    "allocation_seed": roster["seed"],
                },
            )
            elapsed = (time.perf_counter() - start) * 1000
            rid = run["run_id"]
            ids.append(rid)
            save(root / (rid + ".json"), run)
            print(slot["code"], period, rid, flush=True)
            tools.execute(studio, path, run, root / rid)
            timings.append(
                {
                    "run_id": rid,
                    "start_http_ms": elapsed,
                    "wall_ms": (time.perf_counter() - start) * 1000,
                    "requests": studio.calls - calls,
                }
            )
            save(root / "timings.json", timings)
        for rid in ids:
            raw = studio.call("GET", path + "/benchmarks/" + rid + "/raw", raw=True)
            (root / rid / "raw.json").write_bytes(raw)
            trials.append(json.loads(raw))
        save(root / "records.json", {"trials": trials})


if __name__ == "__main__":
    main()
