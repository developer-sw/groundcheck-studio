"""Exercise the offline conversion evidence command with independently authored input."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import ezdxf

ROOT = Path(__file__).resolve().parents[3]


def test_local_conversion_audit_preserves_unknown_changes_and_pins_hashes(tmp_path):
    dwg, native, dxf = [
        tmp_path / name for name in ("original.dwg", "native.json", "derived.dxf")
    ]
    # Only archival bytes are needed. This test does not simulate running a DWG converter.
    dwg.write_bytes(b"AC1027\x00offline audit fixture")
    drawing = ezdxf.new("R2013", units=0)
    marker = drawing.modelspace().add_point((4, 5)).dxf.handle
    added = drawing.modelspace().add_line((0, 0), (3, 6)).dxf.handle
    legend = (
        drawing.layout()
        .add_text("local legend", dxfattribs={"insert": (2, 2)})
        .dxf.handle
    )
    drawing.saveas(dxf)
    native_bytes = {
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {"INSUNITS": 0},
        "OBJECTS": [
            {"entity": "POINT", "handle": [0, 1, int(marker, 16)]},
            {"entity": "LINE", "handle": [0, 4, 0xA1001]},
            {"entity": "TEXT", "handle": [0, 1, int(legend, 16)]},
            {
                "object": "BLOCK_HEADER",
                "name": "*Model_Space",
                "entities": [[4, 1, int(marker, 16)], [4, 4, 0xA1001]],
            },
        ],
    }
    native.write_text(json.dumps(native_bytes), encoding="utf8")
    base = [
        sys.executable,
        str(ROOT / "scripts/audit-cad-conversion.py"),
        "--dwg",
        str(dwg),
        "--native-json",
        str(native),
        "--dxf",
        str(dxf),
        "--original-source-id",
        "source-a",
        "--derived-source-id",
        "source-b",
        "--tool",
        "local CAD",
        "--tool-version",
        "1",
        "--converted-at",
        "2026-01-01T11:42:00+09:00",
        "--coordinate-note",
        "Test frame, unit undetermined",
        "--option=--retain-records",
        "--warning",
        "No survey reference",
        "--conversion-id",
        "receipt",
    ]

    def run(name, *options):
        return subprocess.run(
            [*base, "--output", str(tmp_path / name), *options],
            capture_output=True,
            check=False,
        )

    assert run("audit.json", "--scope", "model").returncode == 0
    body = json.loads((tmp_path / "audit.json").read_bytes())
    audit = body["handle_audit"]
    assert body["original_sha256"] == hashlib.sha256(dwg.read_bytes()).hexdigest()
    assert body["derived_sha256"] == hashlib.sha256(dxf.read_bytes()).hexdigest()
    assert hashlib.sha256(native.read_bytes()).hexdigest() in audit["assessed_scope"]
    assert body["source_unit"] == "unknown" and body["options"] == ["--retain-records"]
    assert (audit["unchanged"], audit["missing"], audit["added"], audit["changed"]) == (
        [marker],
        ["A1001"],
        [added],
        [],
    )
    confirmed = tmp_path / "map.json"
    confirmed.write_text(
        json.dumps([{"original": "a1001", "derived": added}]), encoding="utf8"
    )
    assert run("all.json", "--confirmed-map", str(confirmed)).returncode == 0
    audit = json.loads((tmp_path / "all.json").read_bytes())["handle_audit"]
    assert (
        set(audit["unchanged"]) == {marker, legend}
        and not audit["missing"]
        and not audit["added"]
    )
    assert audit["changed"] == [{"original": "A1001", "derived": added}]
    existing = (tmp_path / "all.json").read_bytes()
    assert (
        run("all.json").returncode != 0
        and (tmp_path / "all.json").read_bytes() == existing
    )
    confirmed.write_text(
        json.dumps([{"original": marker, "derived": added}]), encoding="utf8"
    )
    assert run("bad.json", "--confirmed-map", str(confirmed)).returncode != 0
    assert not (tmp_path / "bad.json").exists()
    native_bytes["FILEHEADER"]["version"] = "AC1018"
    native.write_text(json.dumps(native_bytes), encoding="utf8")
    assert (
        run("wrong-source.json").returncode != 0
        and not (tmp_path / "wrong-source.json").exists()
    )
