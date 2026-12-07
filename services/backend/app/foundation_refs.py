"""Project-scoped immutable records and typed references for business inputs."""

import csv
from datetime import UTC, datetime
from graphlib import CycleError, TopologicalSorter
from io import StringIO

from psycopg import sql
from psycopg.types.json import Jsonb

from .store import Problem, checked, digest, read_one


def now():
    return datetime.now(UTC).isoformat()


def invalid(code, detail):
    raise Problem(422, code, detail)


def document(db, project, table, identifier):
    return read_one(db, table, "id", project, identifier)["document"]


def save_version(db, project, table, schema, id_field, body, **columns):
    value = checked(
        schema, {**body, "project_id": project, "sha256": digest({**body, "project_id": project})}
    )
    fields = {
        "project_id": project,
        "id": value[id_field],
        **columns,
        "sha256": value["sha256"],
        "document": Jsonb(value),
    }
    query = sql.SQL("INSERT INTO {} ({}) VALUES ({}) ON CONFLICT DO NOTHING RETURNING id").format(
        sql.Identifier(table),
        sql.SQL(",").join(map(sql.Identifier, fields)),
        sql.SQL(",").join(sql.Placeholder() for _ in fields),
    )
    if not db.execute(query, list(fields.values())).fetchone():
        raise Problem(
            409, "VERSION_EXISTS", "This immutable version already exists. Choose a new ID."
        )
    return value


def no_cycles(predecessors, code):
    try:
        TopologicalSorter(predecessors).prepare()
    except CycleError:
        invalid(code, "The directed dependencies must be acyclic.")


class References:
    """Resolve each ID inside its own project and declared version, never by label."""

    def __init__(self, db, project, *, context_id=None, manifest_id=None):
        self.db = db
        self.project = project
        self.context = (
            read_one(db, "contexts", "review_context_id", project, context_id)
            if context_id
            else None
        )
        if manifest_id is None and self.context:
            manifest_id = self.context["source_manifest_version_id"]
        self.manifest = (
            document(db, project, "source_manifests", manifest_id) if manifest_id else None
        )
        self._documents = {}

    def doc(self, table, identifier):
        key = (table, identifier)
        if key not in self._documents:
            self._documents[key] = document(self.db, self.project, table, identifier)
        return self._documents[key]

    def source(self, identifier):
        if self.manifest and identifier not in self.manifest["source_version_ids"]:
            invalid(
                "SOURCE_OUTSIDE_MANIFEST",
                "The source version is outside the pinned business manifest.",
            )
        return self.doc("source_versions", identifier)

    def pin(self, value):
        source = self.source(value["source_version_id"])
        anchor = self.doc("evidence", value["evidence_id"])
        if (
            anchor["source_version_id"] != value["source_version_id"]
            or source["sha256"] != value["source_sha256"]
        ):
            invalid(
                "SOURCE_PIN_MISMATCH", "The evidence, source version and original hash must match."
            )
        return anchor

    def resolve(self, ref):
        kind, version, identifier = ref["kind"], ref["version_id"], ref["id"]
        if kind in ("document_row", "procurement_item"):
            source = self.source(version)
            anchor = self.doc("evidence", identifier)
            if (
                anchor["source_version_id"] != version
                or source["kind"] != "csv"
                or anchor["locator_type"] not in ("csv_row", "csv_cell")
            ):
                invalid(
                    "INVALID_DOCUMENT_ROW",
                    "Select an exact row or cell from the pinned CSV version.",
                )
            if not anchor.get("candidate_id"):
                invalid("INVALID_DOCUMENT_ROW", "Select a row verified by the file adapter.")
            feature = self.doc("import_candidates", anchor["candidate_id"])["feature"]
            attrs = feature["attributes"]
            if feature["evidence_id"] != identifier or attrs.get("row", 0) < 2:
                invalid("INVALID_DOCUMENT_ROW", "The reference must address a data row.")
            if kind == "procurement_item" and not (attrs.get("procurement_item_id") or "").strip():
                invalid(
                    "INVALID_PROCUREMENT_ITEM", "The source row has no procurement item identifier."
                )
            return attrs
        scope = {
            "scene_entity": "scene_revision_id",
            "catalog_item": "catalog_version_id",
            "requirement": "requirement_set_version_id",
            "rule": "rule_pack_version_id",
        }[kind]
        if self.context and self.context[scope] != version:
            invalid(
                "REFERENCE_VERSION_MISMATCH",
                "The reference does not belong to this review context.",
            )
        if kind == "scene_entity":
            row = self.db.execute(
                """SELECT v.attributes FROM scene_entities s JOIN entity_versions v USING(project_id,entity_id,version_id)
                   WHERE s.project_id=%s AND s.scene_revision_id=%s AND s.entity_id=%s""",
                (self.project, version, identifier),
            ).fetchone()
            if row:
                return row["attributes"]
        else:
            table, array, key = {
                "catalog_item": ("catalogs", "items", "catalog_item_id"),
                "requirement": ("requirement_sets", "requirements", "requirement_id"),
                "rule": ("rule_packs", "rules", "rule_id"),
            }[kind]
            for item in self.doc(table, version)[array]:
                if item[key] == identifier:
                    return item
        invalid("REFERENCE_NOT_FOUND", "The typed target was not found in the selected version.")

    def local(self, kind, identifier):
        field = {
            "requirement": "requirement_set_version_id",
            "rule": "rule_pack_version_id",
            "scene_entity": "scene_revision_id",
        }[kind]
        return self.resolve({"kind": kind, "version_id": self.context[field], "id": identifier})

    def csv_row(self, pin):
        """Read a cited CSV row, including when the selected anchor is a cell on it."""
        from .import_review import stable

        evidence = self.pin(pin)
        if evidence["locator_type"] not in ("csv_row", "csv_cell"):
            return None
        attrs = self.resolve(
            {
                "kind": "document_row",
                "id": pin["evidence_id"],
                "version_id": pin["source_version_id"],
            }
        )
        anchor_id = stable(evidence["import_result_id"], "anchor", f"R{attrs['row']}")
        whole = self.doc("evidence", anchor_id)
        if whole["source_version_id"] != pin["source_version_id"] or not whole["quote"]:
            invalid("INVALID_DOCUMENT_ROW", "The cited CSV row is missing its original text.")
        cells = next(csv.reader(StringIO(whole["quote"], newline=""), strict=True))
        return attrs["row"], dict(zip(attrs["headers"], cells, strict=True))

    def provenance(self, identifier):
        value = self.doc("data_provenance_versions", identifier)
        if value["review_status"] != "verified":
            invalid("PROVENANCE_NOT_VERIFIED", "Select a verified immutable provenance version.")
        self.pin(value["source"])
        return value
