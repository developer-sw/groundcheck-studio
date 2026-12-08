"""Create a local CadConversionRequest for an existing DWG/DXF conversion."""

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

import ezdxf
from ezdxf.entities import DXFGraphic
from jsonschema import Draft202012Validator

REPO = Path(__file__).resolve().parents[1]
# Vertices, block delimiters and sequence terminators are implementation records.
# ATTRIB is included because its own handle is an original evidence location.
INTERNAL = {"BLOCK", "ENDBLK", "SEQEND", "VERTEX"}


class AuditError(ValueError):
    """Diagnostic safe to report without logging source content."""


def normalized_type(kind):
    for family in ("POLYLINE", "VERTEX", "DIMENSION"):
        if kind.startswith(family + "_"):
            return family
    return {"MINSERT": "INSERT"}.get(kind, kind)


def hex_handle(value):
    if isinstance(value, str) and re.fullmatch("[0-9A-Fa-f]{1,16}", value):
        return format(int(value, 16), "X")
    raise AuditError("Invalid handle in the selected audit scope.")


def collect(pairs):
    handles = {}
    for handle, kind in pairs:
        kind = normalized_type(kind)
        if kind in INTERNAL:
            continue
        handle = hex_handle(handle)
        if handle in handles:
            raise AuditError("Duplicate handle in the selected audit scope.")
        handles[handle] = kind
    return handles


def native_inventory(data, scope):
    objects = data["OBJECTS"]
    if scope == "model":
        blocks = [
            o
            for o in objects
            if o.get("object") == "BLOCK_HEADER"
            and o.get("name", "").casefold() == "*model_space"
        ]
        if len(blocks) != 1 or "entities" not in blocks[0]:
            raise AuditError(
                "The DWG inventory lacks an explicit model-space entity list."
            )
        # The last entry of each LibreDWG handle reference is its absolute value.
        model = {ref[-1] for ref in blocks[0]["entities"]}
    else:
        model = None
    pairs = []
    for record in objects:
        if not record.get("entity"):
            continue
        handle = record["handle"][-1]
        if type(handle) is not int or not 0 < handle < 2**64:
            raise AuditError("The native entity inventory contains an invalid handle.")
        if model is None or handle in model:
            pairs.append((format(handle, "X"), record["entity"]))
    result = collect(pairs)
    if model is not None and len(result) != len(model):
        raise AuditError(
            "A model-space reference has no matching native entity record."
        )
    return result


def handle_audit(original, derived, confirmed):
    unchanged = {
        h for h in original.keys() & derived.keys() if original[h] == derived[h]
    }
    missing, added = original.keys() - unchanged, derived.keys() - unchanged
    conflicts = len((original.keys() & derived.keys()) - unchanged)
    changed = []
    if not isinstance(confirmed, list):
        raise AuditError(
            "The confirmed handle map must be an array of original/derived pairs."
        )
    for pair in confirmed:
        old, new = hex_handle(pair["original"]), hex_handle(pair["derived"])
        if old == new or old not in missing or new not in added:
            raise AuditError(
                "An explicit mapping duplicates an assignment or names an unassessed change."
            )
        missing.remove(old)
        added.remove(new)
        changed.append({"original": old, "derived": new})

    def ordered(values):
        return sorted(values, key=lambda h: int(h, 16))

    return {
        "unchanged": ordered(unchanged),
        "changed": changed,
        "missing": ordered(missing),
        "added": ordered(added),
    }, conflicts


def generate(args):
    if datetime.fromisoformat(args.converted_at).utcoffset() is None:
        raise AuditError("Supply the conversion timestamp with its UTC offset.")
    with args.dwg.open("rb") as stream:
        version = stream.read(6).decode("ascii")
        stream.seek(0)
        sha_dwg = hashlib.file_digest(stream, "sha256").hexdigest()
    with args.native_json.open("rb") as stream:
        sha_inventory = hashlib.file_digest(stream, "sha256").hexdigest()
        stream.seek(0)
        native = json.load(stream)
    if (
        not re.fullmatch(r"AC[0-9]{4}", version)
        or native["FILEHEADER"]["version"] != version
    ):
        raise AuditError(
            "DWG signature and supplied native inventory format do not match."
        )
    original = native_inventory(native, args.scope)
    with args.dxf.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    doc = ezdxf.readfile(args.dxf, errors="strict")
    with args.dxf.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise AuditError("DXF was modified during the handle audit.")
    source = doc.modelspace() if args.scope == "model" else doc.entitydb.values()
    derived = collect(
        (e.dxf.handle, e.dxftype()) for e in source if isinstance(e, DXFGraphic)
    )
    confirmed = (
        json.loads(args.confirmed_map.read_bytes()) if args.confirmed_map else []
    )
    audit, conflicts = handle_audit(original, derived, confirmed)
    scope = (
        "top-level model-space graphics"
        if args.scope == "model"
        else "graphics in model, paper spaces and block definitions; excludes delimiters and vertex subrecords"
    )
    audit["assessed_scope"] = (
        f"{scope}; unchanged means same handle and entity family; native inventory SHA-256 {sha_inventory}"
    )
    if "INSUNITS" not in native["HEADER"]:
        unit = "unknown (INSUNITS absent)"
    else:
        code = int(native["HEADER"]["INSUNITS"])
        unit = (
            "unknown"
            if code == 0
            else {1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m", 7: "km", 10: "yd"}.get(
                code, f"INSUNITS_{code}"
            )
        )
    warnings = list(args.warning)
    if conflicts:
        warnings.append(
            f"{conflicts} shared handle numbers have different entity families; inspect their source and derivative records."
        )
    if int(doc.header.get("$INSUNITS", 0)) != native["HEADER"].get("INSUNITS", 0):
        warnings.append(
            "DWG and DXF declared units differ; compare the frame before spatial approval."
        )
    if args.scope != "model" and not original:
        warnings.append(
            "No graphical entity records found in the supplied native inventory."
        )
    output = {
        "conversion_id": args.conversion_id or str(uuid4()),
        "original_source_version_id": args.original_source_id,
        "derived_source_version_id": args.derived_source_id,
        "original_sha256": sha_dwg,
        "derived_sha256": digest,
        "tool": args.tool,
        "tool_version": args.tool_version,
        "options": args.option,
        "converted_at": args.converted_at,
        "source_unit": unit,
        "coordinate_note": args.coordinate_note,
        "handle_audit": audit,
        "warnings": warnings,
    }
    defs = json.loads((REPO / "contracts/domain.schema.json").read_bytes())["$defs"]
    validator = Draft202012Validator(
        {"$defs": defs, "$ref": "#/$defs/CadConversionRequest"},
        format_checker=Draft202012Validator.FORMAT_CHECKER,
    )
    error = next(validator.iter_errors(output), None)
    if error:
        raise AuditError(
            f"Conversion request violates {error.validator} at {error.json_path}."
        )
    return output


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Select the LibreDWG JSON produced from the very same DWG. A shared file-format signature alone cannot identify two files as the same drawing. Keep the output outside public source control.",
    )
    for flag in ("dwg", "native-json", "dxf", "output"):
        parser.add_argument("--" + flag, type=Path, required=True)
    for flag in (
        "original-source-id",
        "derived-source-id",
        "tool",
        "tool-version",
        "converted-at",
        "coordinate-note",
    ):
        parser.add_argument("--" + flag, required=True)
    parser.add_argument("--conversion-id")
    parser.add_argument(
        "--scope", choices=("all-graphics", "model"), default="all-graphics"
    )
    parser.add_argument(
        "--option",
        action="append",
        default=[],
        help="One original converter argument; repeat as --option=VALUE.",
    )
    parser.add_argument(
        "--warning",
        action="append",
        default=[],
        help="One recorded conversion warning.",
    )
    parser.add_argument(
        "--confirmed-map",
        type=Path,
        help="Optional reviewed JSON list of original/derived hex handle pairs.",
    )
    args = parser.parse_args()
    try:
        output = generate(args)
        with NamedTemporaryFile(
            mode="w",
            dir=args.output.parent,
            encoding="utf8",
            newline="\n",
            delete=False,
        ) as stream:
            tmp = Path(stream.name)
            try:
                json.dump(output, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
                stream.close()
                if os.name == "nt":
                    tmp.rename(args.output)  # Windows rename is exclusive.
                else:
                    os.link(tmp, args.output)
            finally:
                stream.close()
                tmp.unlink(missing_ok=True)
    except FileExistsError:
        parser.exit(1, "Output already exists. Choose a new local filename.\n")
    except (
        OSError,
        UnicodeError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        ezdxf.DXFError,
    ) as exc:
        if isinstance(exc, AuditError):
            parser.exit(1, f"{exc}\n")
        parser.exit(
            1, f"Could not read the local conversion inputs ({type(exc).__name__}).\n"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
