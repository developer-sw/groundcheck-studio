"""Exercise the two matched methods on identical kinds of previously sealed synthetic input.

This is a developer-operated, automated tools trial. The solver never reads the scoring key.
Requires Windows Excel, pdfplumber, ezdxf and a loopback Studio QA server.
"""

import argparse
import csv
import json
import math
import re
import subprocess
import time
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

import ezdxf
import pdfplumber


def stamp():
    return datetime.now(UTC).isoformat()


def num(v):
    # Only comparisons at the source precision (0.01 m) are scored.
    return format(Decimal(str(v)).quantize(Decimal(".01")), "f")


class Studio:
    def __init__(self, url, audit):
        self.url = url.rstrip("/")
        self.calls = 0
        self.audit = audit

    def call(self, method, path, data=None, raw=False):
        binary = isinstance(data, bytes)
        body = (
            data
            if binary
            else json.dumps(data, ensure_ascii=False).encode()
            if data is not None
            else None
        )
        headers = {
            "Content-Type": "application/octet-stream"
            if binary
            else "application/json",
            "Idempotency-Key": str(uuid4()),
        }
        req = Request(
            self.url + "/api/v1" + path, data=body, method=method, headers=headers
        )
        for attempt in range(1, 9):
            self.calls += 1
            try:
                with urlopen(req, timeout=90) as response:
                    return response.read() if raw else json.load(response)
            except (HTTPError, URLError, TimeoutError) as exc:
                code = getattr(exc, "code", None)
                with self.audit.open("a", encoding="utf-8") as f:
                    f.write(
                        json.dumps(
                            dict(
                                timestamp=stamp(),
                                method=method,
                                path=path,
                                code=code,
                                attempt=attempt,
                            )
                        )
                        + "\n"
                    )
                if attempt == 8 or (code is not None and code not in (502, 503, 504)):
                    raise RuntimeError(
                        f"{method} {path}: {type(exc).__name__} {code}"
                    ) from None
                time.sleep(1)

    def import_source(self, project, name, data):
        kind = name.split(".")[-1]
        h = sha256(data).hexdigest()
        item = self.call(
            "POST",
            project + "/uploads",
            dict(
                name=name,
                sha256=h,
                size_bytes=len(data),
                synthetic=True,
                allow_external_ai=False,
                kind=kind,
                mime_type={
                    "pdf": "application/pdf",
                    "csv": "text/csv",
                    "dxf": "application/dxf",
                }[kind],
            ),
        )
        path = project + "/uploads/" + item["upload_id"] + "/content"
        self.call("PUT", path, data)
        source = self.call(
            "POST",
            project + "/uploads/finalize",
            {"upload_id": item["upload_id"], "sha256": h},
        )
        job = self.call(
            "POST",
            project + "/imports",
            dict(
                source_version_id=source["source_version_id"],
                mapping_profile_id=None,
                calibration_version_id=None,
            ),
        )
        rid = job["job_id"]
        for _ in range(200):
            outcome = self.call("GET", project + "/jobs/" + rid)
            if outcome["status"] == "succeeded":
                break
            if outcome["status"] in ("failed", "cancelled"):
                raise ValueError(outcome["error_code"])
            time.sleep(0.2)
        else:
            raise TimeoutError("E04 import timeout")
        features = [
            r["feature"]
            for r in self.call(
                "GET", project + "/imports/" + rid + "/candidates?limit=200"
            )["items"]
            if r["feature"]
        ]
        return source["source_version_id"], rid, features


def text_values(body):
    # Locate document fields by labels in observed text, independent of numeric values.
    clean = re.sub(r"\s+", "", body)

    def take(pattern):
        hit = re.search(pattern, clean)
        if not hit:
            raise ValueError("Missing document field: " + pattern)
        return float(hit.group(1))

    labels = dict(
        old="이전보행로",
        new="승인개정",
        diameter="수목규격",
        s1="연관지주대",
        s2="유지지주대",
        unknown="관로",
    )
    refs = {}
    for key, heading in labels.items():
        section = re.search(r"(R[0-9]+)" + heading, clean)
        if not section:
            raise ValueError("Missing section locator: " + heading)
        refs[key] = "brief.pdf#p1:" + section.group(1)
    n = r"([0-9]+(?:\.[0-9]+)?)"
    return dict(
        refs=refs,
        old=take("이전설계폭은" + n + "m"),
        new=take("승인폭은" + n + "m"),
        diameter=take(r"근원직경을[0-9.]+cm에서" + n + "cm"),
        s1=take("S-01지주대의승인높이는" + n + "m"),
        s2=take("S-02는변경하지않는다.승인높이는" + n + "m"),
        unknown="기록은미제공" in clean,
    )


def dimensions(vertices, trees, point):
    return dict(
        length=max(p[0] for p in vertices) - min(p[0] for p in vertices),
        width=max(p[1] for p in vertices) - min(p[1] for p in vertices),
        trees=trees,
        bench=point,
    )


def normal_drawing(file):
    ms = ezdxf.readfile(file).modelspace()
    path = ms.query('LWPOLYLINE[layer=="PATH"]').first
    return dimensions(
        path.get_points("xy"),
        len(ms.query('POINT[layer=="TREE"]')),
        list(ms.query('POINT[layer=="BENCH"]').first.dxf.location)[:2],
    )


def studio_drawing(features):
    grouped = {
        layer: [
            f["geometry"] for f in features if f["layer"] == layer and f["geometry"]
        ]
        for layer in ("PATH", "TREE", "BENCH")
    }
    shape = grouped["PATH"][0]
    return dimensions(
        shape["rings"][0] if shape["type"] == "polygon" else shape["coordinates"],
        len(grouped["TREE"]),
        grouped["BENCH"][0]["coordinates"],
    )


def excel(folder, length, old, new):
    cmd = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(Path(__file__).with_name("benchmark-excel.ps1")),
        "-Ledger",
        str(folder / "ledger.csv"),
        "-LengthM",
        str(length),
        "-BaseWidth",
        str(old),
        "-DesignWidth",
        str(new),
    ]
    cp = subprocess.run(cmd, capture_output=True, timeout=45, check=False)
    if cp.returncode:
        raise RuntimeError(
            "Excel workbook calculation unsuccessful: "
            + cp.stderr.decode(errors="replace")[:260]
        )
    return json.loads(cp.stdout.decode("utf-8-sig"))


def load_inputs(studio, project, run, folder, meta):
    sources = {}
    path = project + "/benchmarks/" + run["run_id"]
    for f in run["protocol"]["files"]:
        name = f["name"]
        data = studio.call("GET", path + "/files/" + name, raw=True)
        assert sha256(data).hexdigest() == f["sha256"]
        (folder / name).write_bytes(data)
        if run["plan"]["method"] == "studio":
            sid, rid, features = studio.import_source(project, name, data)
            meta[name] = {
                "source_version_id": sid,
                "import_result_id": rid,
                "sha256": f["sha256"],
            }
            sources[name] = features
    if run["plan"]["method"] == "standard":
        with pdfplumber.open(folder / "brief.pdf") as pdf:
            doc = text_values(pdf.pages[0].extract_text())
        return (
            doc,
            normal_drawing(folder / "plan.dxf"),
            normal_drawing(folder / "asbuilt.dxf"),
            None,
        )

    def evidence(feature):
        return (
            studio.call("GET", project + "/evidence/" + feature["evidence_id"])["quote"]
            or ""
        )

    text = "\n".join(evidence(f) for f in sources["brief.pdf"] if f["layer"] == "text")
    if not text:
        text = "\n".join(evidence(f) for f in sources["brief.pdf"])
    ledger = {}
    row_ids = {}
    for f in sources["ledger.csv"]:
        if f["layer"] == "rows":
            cells = next(csv.reader([evidence(f)]))
            ledger[cells[0]] = float(cells[1])
            row_ids[cells[0]] = f["attributes"]["row"]
    ledger["rows"] = row_ids
    return (
        text_values(text),
        studio_drawing(sources["plan.dxf"]),
        studio_drawing(sources["asbuilt.dxf"]),
        ledger,
    )


def response(k, v, sources, comparison=None):
    finding = (
        "unknown"
        if v is None
        else "mismatch"
        if comparison is not None and abs(comparison) > 0.00001
        else "confirmed"
    )
    return dict(
        key=k, value=num(v) if v is not None else None, sources=sources, finding=finding
    )


def execute(studio, project, run, folder):
    folder.mkdir(parents=True)
    url = project + "/benchmarks/" + run["run_id"]
    crossed = run["protocol"]["edition"] == "gc16-v2"
    vals = None
    doc = plan = built = ledger = None
    meta = {}
    mode = run["plan"]["method"]
    for task in run["protocol"]["tasks"]:
        k = task["task"]
        start = stamp()
        clock = time.monotonic_ns()
        initial_calls = studio.calls
        phases = dict(setup=0, analysis=0, review=0, report=0, provider_wait=0)
        report = ""
        responses = []
        note = "Windows 개발 자동화. 사람 조작 횟수 미측정."

        def lap(phase, phases=phases):
            nonlocal clock
            now = time.monotonic_ns()
            phases[phase] += (now - clock) // 1_000_000
            clock = now

        try:
            if k == "A":
                doc, plan, built, ledger = load_inputs(
                    studio, project, run, folder, meta
                )
                lap("setup")
                responses = [
                    response(
                        "width",
                        plan["width"],
                        [doc["refs"]["new"], "plan.dxf#PATH"],
                        doc["new"] - plan["width"],
                    ),
                    response("old_width", doc["old"], [doc["refs"]["old"]]),
                ]
            elif k == "B":
                if mode == "standard":
                    vals = excel(folder, plan["length"], doc["old"], plan["width"])
                    ledger = {
                        "S-01": vals["s1"],
                        "S-02": vals["s2"],
                        "PAVE": vals["price"],
                    }
                    ledger["rows"] = vals["rows"]
                    lap("setup")
                    meta["spreadsheet_version"] = vals["version"]
                responses = [
                    response("diameter", doc["diameter"], [doc["refs"]["diameter"]])
                ]
                for idx, id_ in enumerate(("S-01", "S-02"), 1):
                    diff = ledger[id_] - doc["s" + str(idx)]
                    responses.append(
                        response(
                            "support" + str(idx),
                            diff,
                            [
                                doc["refs"]["s" + str(idx)],
                                "ledger.csv#row" + str(ledger["rows"][id_]),
                            ],
                            diff,
                        )
                    )
            elif k == "C":
                for key, field, layer in (
                    ("as_width", "width", "PATH"),
                    ("trees", "trees", "TREE"),
                    ("bench", "bench", "BENCH"),
                ):
                    delta = (
                        math.dist(plan[field], built[field])
                        if key == "bench"
                        else abs(plan[field] - built[field])
                    )
                    responses.append(
                        response(
                            key,
                            delta,
                            ["plan.dxf#" + layer, "asbuilt.dxf#" + layer],
                            delta,
                        )
                    )
                if not doc["unknown"]:
                    raise ValueError("Depth needs manual assessment")
                responses.append(response("depth", None, [doc["refs"]["unknown"]]))
            else:
                if mode == "standard":
                    if not crossed:
                        vals = excel(folder, plan["length"], doc["old"], plan["width"])
                    area, cost = vals["area"], vals["cost"]
                else:
                    area = plan["length"] * (plan["width"] - doc["old"])
                    cost = area * ledger["PAVE"]
                refs = [doc["refs"]["old"], "plan.dxf#PATH"]
                responses = [
                    response("area", area, refs),
                    response(
                        "cost",
                        cost,
                        refs + ["ledger.csv#row" + str(ledger["rows"]["PAVE"])],
                    ),
                ]
                lap("analysis")
                report = (
                    f"{run['protocol']['label']} 합성 설계 개정. {plan['length']} m × ({plan['width']} − {doc['old']}) m = {num(area)} ㎡. "
                    f"{num(area)} ㎡ × {ledger['PAVE']} 원/㎡ = {num(cost)}원. 재료비만 포함. "
                    "근거 " + ", ".join(responses[1]["sources"])
                )
                if crossed:
                    report += "\n후속 검토: 승인 범위, 납품 규격 및 현장 실측과 대조 후 재산출."
                (folder / "report.md").write_text(report, encoding="utf-8")
                lap("report")
            lap("analysis")
            # Confirm values have a nonempty citation and every cited source really was downloaded.
            for a in responses:
                assert all(
                    (folder / ref.split("#", 1)[0]).is_file() for ref in a["sources"]
                )
            lap("review")
            status = "completed"
        except Exception as exc:
            note = f"{type(exc).__name__}: {exc}"
            status = "failed"
            lap("analysis")
        obs = dict(
            task=k,
            status=status,
            started_at=start,
            ended_at=stamp(),
            phase_ms=phases,
            actions=None,
            transport_calls=studio.calls - initial_calls,
            ai_mode="none",
            ai_job_ids=[],
            answers=responses,
            note=note,
            report=report,
        )
        studio.call("POST", url + "/observations", obs)
        if status == "failed":
            stopped = studio.call(
                "POST", url + "/finish", dict(status="discontinued", reason=note[:1000])
            )
            (folder / "raw.json").write_text(
                json.dumps(stopped, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            raise RuntimeError(note)
    result = studio.call(
        "POST",
        url + "/finish",
        dict(
            status="completed",
            reason="자동 도구 A~D 실행. 사람 업무시간 비교는 미수행.",
        ),
    )
    if crossed:
        assert result["result"] is None and result["sealed_status"] == "completed"
        (folder / "receipt.json").write_text(
            json.dumps(result, ensure_ascii=False), encoding="utf8"
        )
    else:
        downloaded = studio.call("GET", url + "/raw", raw=True)
        assert json.loads(downloaded) == result
        (folder / "raw.json").write_bytes(downloaded)
    (folder / "sources.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url",
        default="http://127.0.0.1:19471",
        choices=["http://127.0.0.1:19471", "http://127.0.0.1:5173"],
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    studio = Studio(args.url, args.output / "transport-errors.jsonl")
    project = studio.call(
        "POST",
        "/projects",
        dict(name="AT-47 합성 동일 과업 비교", data_policy="synthetic_only"),
    )
    p = "/projects/" + project["project_id"]
    records = []
    for order in ("east_standard", "east_studio"):
        pair = str(uuid4())
        for period in (1, 2):
            standard = (order.endswith("standard")) == (period == 1)
            tools = (
                "Microsoft Excel 16.0 COM; pdfplumber "
                + pdfplumber.__version__
                + "; ezdxf "
                + ezdxf.__version__
                if standard
                else "GroundCheck Studio P7 HTTP · E04 PDF/DXF/CSV adapter and evidence · benchmark-v1"
            )
            run = studio.call(
                "POST",
                p + "/benchmarks",
                dict(
                    pair_id=pair,
                    period=period,
                    sequence=order,
                    participant="automation-" + order,
                    skill="Fixture-aware developer scripted observations",
                    cohort="automation",
                    tools=tools,
                ),
            )
            folder = args.output / run["run_id"]
            result = execute(studio, p, run, folder)
            records.append(result)
            print(
                run["protocol"]["dataset"],
                run["plan"]["method"],
                result["result"]["score"],
                flush=True,
            )
    summary = {
        "project_id": project["project_id"],
        "sample": "development automation",
        "runs": [r["run_id"] for r in records],
        "human_participants": 0,
        "paid_api_calls": 0,
        "dataset_crossed": True,
    }
    (args.output / "index.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
