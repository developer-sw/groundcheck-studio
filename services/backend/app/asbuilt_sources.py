"""Pin reviewed document/scene mappings and resolve only the original parser's data."""

import re
from collections import defaultdict
from decimal import Decimal

from .foundation_refs import References, invalid
from .source_spatial import geometry
from .store import checked, read_one, scene

LENGTH = {"m": Decimal(1), "cm": Decimal(".01"), "mm": Decimal(".001")}
DECIMAL = re.compile(r"[+-]?\d{1,16}(?:\.\d{1,9})?")
UNIT_SUFFIX = re.compile(r"_(mm|cm|m)$")
LABELS = {
    "width": ("폭", "너비"),
    "height": ("높이", "수고"),
    "length": ("길이",),
    "depth": ("깊이",),
    "root_collar_diameter": ("근원직경",),
    "dbh": ("흉고직경",),
    "species": ("수종",),
    "specification": ("규격",),
}


def number(value):
    raw = str(value).strip()
    return Decimal(raw) if DECIMAL.fullmatch(raw) else None


def formatted(value):
    if not value:
        return "0"
    value = format(value, "f")
    return value.rstrip("0").rstrip(".") if "." in value else value


def semantic(key):
    for prefix in ("recorded_", "asbuilt_", "observed_"):
        key = key.removeprefix(prefix)
    return UNIT_SUFFIX.sub("", key)


def suffix(key):
    found = UNIT_SUFFIX.search(key)
    return found[1] if found else None


def anchor_pin(refs, identifier):
    anchor = refs.doc("evidence", identifier)
    sid = anchor["source_version_id"]
    return {
        "evidence_id": identifier,
        "source_version_id": sid,
        "source_sha256": refs.source(sid)["sha256"],
    }


def prepare(db, project, body):
    checked("AsBuiltMappingInput", body)
    context = read_one(db, "contexts", "review_context_id", project, body["review_context_id"])
    actual = scene(db, project, context["scene_revision_id"])
    entities = {e["entity_id"] for e in actual["entities"]}
    refs = References(db, project)
    sources = {}
    for requested in body["sources"]:
        sid, jid = requested["source_version_id"], requested["import_result_id"]
        if sid in sources:
            invalid("DUPLICATE_SOURCE", "Select each as-built version once.")
        source = refs.source(sid)
        result = refs.doc("import_results", jid) if jid else {}
        if result and result["source_version_id"] != sid:
            invalid("IMPORT_SOURCE_MISMATCH", "Select the import result for this original version.")
        sources[sid] = {
            **requested,
            "source_sha256": source["sha256"],
            "adapter_version": result.get("adapter_version"),
            "parse_status": result.get("status", "unparsed"),
            "calibration_version_id": result.get("calibration_version_id"),
            "mapping_profile_id": result.get("mapping_profile_id"),
        }
    for entry in body["entries"]:
        source = sources.get(entry["source_version_id"])
        if not source or set(entry["entity_ids"]) - entities:
            invalid(
                "MAPPING_SCOPE_MISMATCH",
                "Select objects in the approved scene and a source in this dossier.",
            )
        if entry.get("landscape_record_id"):
            record = refs.doc("landscape_records", entry["landscape_record_id"])
            origin = read_one(
                db, "contexts", "review_context_id", project, record["review_context_id"]
            )
            target = record["target"]
            ancestor = db.execute(
                """WITH RECURSIVE history(id) AS (
                  VALUES (%s::text) UNION SELECT s.parent_revision_id FROM scenes s JOIN history h ON s.scene_revision_id=h.id
                  WHERE s.project_id=%s AND s.parent_revision_id IS NOT NULL)
                  SELECT 1 FROM history WHERE id=%s""",
                (context["scene_revision_id"], project, origin["scene_revision_id"]),
            ).fetchone()
            if (
                target["kind"] != "scene_entity"
                or entry["entity_ids"] != [target["id"]]
                or target["version_id"] != origin["scene_revision_id"]
                or not ancestor
                or origin["catalog_version_id"] != context["catalog_version_id"]
            ):
                invalid(
                    "LANDSCAPE_RECORD_MISMATCH",
                    "The reviewed material must identify this design object and catalog.",
                )
            design = References(db, project, context_id=context["review_context_id"])
            for pid in record["provenance_ids"]:
                design.provenance(pid)
        for eid in entry["evidence_ids"]:
            anchor = refs.doc("evidence", eid)
            if (
                not source["import_result_id"]
                or anchor.get("import_result_id") != source["import_result_id"]
                or anchor["source_version_id"] != source["source_version_id"]
            ):
                invalid(
                    "MAPPING_EVIDENCE_MISMATCH",
                    "The anchor must come from the selected import of this source.",
                )
            candidate = refs.doc("import_candidates", anchor["candidate_id"])
            if (
                candidate["feature"]["evidence_id"] != eid
                or candidate["import_result_id"] != source["import_result_id"]
            ):
                invalid(
                    "MAPPING_EVIDENCE_MISMATCH",
                    "The parser candidate does not match this evidence.",
                )
    return {**body, "sources": list(sources.values())}


class Observations:
    def __init__(self, db, project):
        self.db, self.project = db, project
        self.refs = References(db, project)
        self.inventories = {}

    def data(self, entry):
        records = []
        for eid in entry["evidence_ids"]:
            anchor = self.refs.doc("evidence", eid)
            feature = self.refs.doc("import_candidates", anchor["candidate_id"])["feature"]
            pin = anchor_pin(self.refs, eid)
            row = (
                self.refs.csv_row(pin)
                if anchor["locator_type"] in ("csv_cell", "csv_row")
                else None
            )
            records.append((pin, anchor, feature, row[1] if row else None))
        return records

    def inventory(self, source):
        """Index parsed CSV rows once, including adjacent rows the reviewer didn't click."""
        jid = source["import_result_id"]
        if jid not in self.inventories:
            by_target = defaultdict(list)
            all_rows = self.db.execute(
                """SELECT id FROM evidence WHERE project_id=%s AND document->>'import_result_id'=%s
                   AND document->>'locator_type'='csv_row' ORDER BY document->>'locator'""",
                (self.project, jid),
            )
            for item in all_rows:
                pin = anchor_pin(self.refs, item["id"])
                _, row = self.refs.csv_row(pin)
                by_target[row.get("entity_id")].append((pin, row))
            self.inventories[jid] = by_target
        return self.inventories[jid]

    def location(self, source, record, frame_id, tolerance):
        _, anchor, feature, _ = record
        cal_id = source["calibration_version_id"]
        if (not cal_id or not feature["geometry"] or anchor["locator_type"] not in ("dxf_entity","ifc_entity")
                or feature["attributes"].get("entity_type") in ("TEXT","ATTRIB","MTEXT","ATTDEF")):
            return None
        cal = self.refs.doc("calibrations", cal_id)
        if (
            cal["status"] != "confirmed"
            or cal["frame_version_id"] != frame_id
            or cal["source_version_id"] != source["source_version_id"]
            or cal["residual_m"] is None or Decimal(str(cal["residual_m"])) > tolerance
            or cal.get("page") != anchor.get("page")
            and cal.get("page") is not None
        ):
            return None
        return geometry(cal["matrix_row_major"], feature["geometry"])


def linked_identifier(eid, anchor, feature, row):
    if row is not None:
        return row.get("entity_id") == eid
    if feature["layer"] == eid or feature["key"] == eid:
        return True
    return (
        re.search(r"(?<![\w-])" + re.escape(eid) + r"(?![\w-])", anchor.get("quote") or "")
        is not None
    )


def recorded_property(entry, record, approved_unit):
    _, anchor, feature, row = record
    field = entry["field"]
    base = semantic(field)
    if row is not None:
        column = entry.get("column")
        if not column and anchor["locator_type"] == "csv_cell":
            attrs = feature["attributes"]
            column = attrs["headers"][attrs["column"] - 1]
        columns = [c for c in row if semantic(c) == base]
        if column:
            columns = [c for c in columns if c == column]
        if len(columns) != 1:
            return None
        column = columns[0]
        # Only the mapped cell may attest a single-column value; row anchors cover the whole record.
        attrs = feature["attributes"]
        if anchor["locator_type"] == "csv_cell" and attrs["headers"][attrs["column"] - 1] != column:
            return None
        value = row[column].strip()
        unit = suffix(column) or row.get(base + "_unit") or row.get("unit")
        if approved_unit in LENGTH:
            return (
                (number(value) * LENGTH[unit], "m")
                if number(value) is not None and unit in LENGTH
                else None
            )
        return (value, None) if value else None
    quote = (anchor.get("quote") or "").strip()
    aliases = {field, base, *LABELS.get(base, ())}
    name = "|".join(re.escape(a) for a in sorted(aliases, key=len, reverse=True))
    if approved_unit in LENGTH:
        # Text contains one explicit measurement for the selected metric. A range is ambiguous.
        pattern = rf"(?:^|[\s,(])(?:{name})(?:은|는|이|가)?\s*[:=]?\s*([+-]?\d+(?:\.\d+)?)\s*(mm|cm|m)(?![A-Za-z])"
        matches = re.findall(pattern, quote, re.IGNORECASE)
        measurements = re.findall(
            r"[+-]?\d+(?:\.\d+)?\s*(?:mm|cm|m)(?![A-Za-z])", quote, re.IGNORECASE
        )
        if (
            len(matches) != 1
            or len(measurements) != 1
            or re.search(r"이상|이하|초과|미만|(?:>=|<=|±|~)", quote)
        ):
            return None
        value, unit = matches[0]
        q = number(value)
        return (q * LENGTH[unit.lower()], "m") if q is not None else None
    text = re.search(rf"(?:^|[\s,(])(?:{name})\s*[:=]\s*([^,;\n]+)$", quote, re.IGNORECASE)
    return (text[1].strip(), None) if text and text[1].strip() else None
