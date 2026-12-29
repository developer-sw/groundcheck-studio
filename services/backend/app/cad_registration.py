"""Compare only geometry whose reviewed CAD placement reaches the pinned project frame."""

from .adapters import INSTANCE_READERS
from .cad_units import held_anchors

REGISTRATION_INPUT = "도면별 공통 기준점·단위와 같은 장면 판본의 승인된 좌표 정합"


class CadRegistration:
    scale_pending = frozenset()

    def __init__(self, db, project, context, scene):
        self.basis = {}
        self.verified = set()
        self.unresolved_pairs = set()
        held = held_anchors(db, project, {a for e in scene["entities"] for a in e["evidence_ids"]})
        self.scale_pending = {
            e["entity_id"] for e in scene["entities"] if held.intersection(e["evidence_ids"])
        }
        entities = [
            e for e in scene["entities"] if "cad_class" in e or "cad_instance" in e
        ]
        if not entities:
            return
        anchors = {eid for e in entities for eid in e["evidence_ids"]}
        imports = {
            r["id"]: (r["source_version_id"], r["calibration_id"])
            for r in db.execute(
                """SELECT e.id,e.source_version_id,r.document->>'calibration_version_id' AS calibration_id
                   FROM evidence e JOIN import_results r ON r.project_id=e.project_id
                    AND r.id=e.document->>'import_result_id'
                   WHERE e.project_id=%s AND e.id=ANY(%s) AND r.document->>'adapter_version'=ANY(%s)""",
                (project, list(anchors), [str(v) for v in INSTANCE_READERS]),
            )
        }
        for entity in entities:
            actual = next(
                (imports[e] for e in entity["evidence_ids"] if e in imports), None
            )
            sid = entity.get("cad_instance", {}).get("source_version_id")
            self.basis[entity["entity_id"]] = actual or (
                sid or entity["entity_id"],
                None,
            )
        pinned = db.execute(
            "SELECT document FROM source_manifests WHERE project_id=%s AND id=%s",
            (project, context["source_manifest_version_id"]),
        ).fetchone()["document"]
        self.verified = {
            (r["sid"], r["id"])
            for r in db.execute(
                """SELECT id,document->>'source_version_id' AS sid FROM calibrations
                   WHERE project_id=%s AND id=ANY(%s) AND document->>'status'='confirmed'
                   AND document->>'frame_version_id'=%s""",
                (project, pinned["calibration_version_ids"], scene["frame_version_id"]),
            )
        }
        for row in db.execute(
            "SELECT document FROM cad_bundles WHERE project_id=%s AND id=ANY(%s)",
            (project, pinned.get("cad_bundle_ids", [])),
        ):
            for ref in row["document"]["placements"]:
                if (
                    ref["space"] == "model"
                    and ref["status"] != "resolved"
                    and ref["target_source_version_id"]
                ):
                    self.unresolved_pairs.add(
                        frozenset(
                            (
                                ref["owner_source_version_id"],
                                ref["target_source_version_id"],
                            )
                        )
                    )

    def needs_controls(self, ids):
        if self.scale_pending.intersection(ids):
            return True
        if not self.basis:
            return False
        bases = {self.basis.get(eid) for eid in ids}
        if len(bases) <= 1:
            return False
        drawn = {key for key in bases if key is not None}
        return not drawn.issubset(self.verified) or any(
            pair.issubset({key[0] for key in drawn}) for pair in self.unresolved_pairs
        )

    def needs_document_controls(self, eid, source_id):
        """A separate surveyed document is in the project frame only after its own calibration."""
        if eid in self.scale_pending:
            return True
        basis = self.basis.get(eid)
        return basis is not None and (
            basis not in self.verified
            or frozenset((basis[0], source_id)) in self.unresolved_pairs
        )


def display_only(entity):
    return entity.get("cad_class") in {
        "background",
        "reference_proxy",
        "unclassified",
        "annotation",
        "legend",
        "schedule",
    }


def cad_scene(scene):
    return bool(
        scene
        and any("cad_class" in e or "cad_instance" in e for e in scene["entities"])
    )
