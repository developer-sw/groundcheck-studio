"""A separately seeded, repeatable physical analysis study with its own source bytes."""

import hashlib
import json

from .store import ROOT, seed_bundle
from .workspace import starter_bundle

SOURCE_PATH = "fixtures/physical/study-v1.json"


def seed_study(db, project_id):
    source = (ROOT / SOURCE_PATH).read_bytes()
    data = json.loads(source)
    bundle = starter_bundle(
        {
            "project_id": project_id,
            "name": "환경 분석 · 합성 측량 사례 " + project_id[-8:],
            "archived": False,
            "data_policy": "synthetic_only",
        }
    )
    bundle["sources"] = [
        {
            "source_version_id": "physical_source_v1",
            "project_id": project_id,
            "name": "환경분석 합성 측량·설계 원본.json",
            "mime_type": "application/json",
            "kind": "text",
            "sha256": hashlib.sha256(source).hexdigest(),
            "synthetic": True,
            "storage_key": SOURCE_PATH,
            "status": "processed",
            "revision_label": "v1",
        }
    ]
    bundle["evidence"] = [
        {
            "evidence_id": "ev_phys_" + k,
            "source_version_id": "physical_source_v1",
            "locator_type": "text_span",
            "page": None,
            "quote": line,
            "locator": "/notes/" + k,
            "verification": "confirmed",
            "synthetic": True,
        }
        for k, line in data["notes"].items()
    ]
    bundle["frame"].update(
        north_rotation_deg=0,
        vertical_datum="TEST-Z",
        status="synthetic_confirmed",
        origin_note="합성 측량 로컬 원점",
    )
    bundle["source_manifest"].update(
        source_version_ids=["physical_source_v1"],
        calibration_version_ids=[],
        mapping_profile_versions=[],
    )
    bundle["catalog"]["items"] = []
    bundle["scene"]["entities"] = data["entities"]
    bundle["analysis_profile"].update(data["profile"])
    bundle["rule_pack"]["rules"] = [
        {
            "rule_id": "design_width",
            "version": "1.0",
            "evaluator_key": "path_width",
            "evaluator_version": "1.0",
            "scope_kinds": ["path"],
            "scope_entity_ids": ["path_walk"],
            "parameters": [
                {
                    "key": "min_width_m",
                    "unit": "m",
                    "state": "known",
                    "value": 1.8,
                    "evidence_ids": ["ev_phys_walk"],
                }
            ],
            "required_inputs": ["path_width"],
            "severity": "blocking",
            "enforcement": "hard",
            "evidence_ids": ["ev_phys_walk"],
            "synthetic": True,
        }
    ]
    return seed_bundle(db, bundle, members=(("local-editor", "owner"), ("local-viewer", "viewer")))
