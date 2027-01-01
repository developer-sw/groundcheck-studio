"""One validation boundary for scene reads, editing, sunlight and fixed exports.

Short database snapshots are separated from isolated CAD parsing. Only sheet
facts are cached. Project policy, branch membership, ordered roles and content
integrity are checked for each use, including warm reads and worker execution.
"""

import hashlib
import math
from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock

from . import (
    cad_store,
    import_jobs,
    site_editions,
    site_lineage,
    site_review,
    site_roles,
    source_objects,
)
from .store import Problem, connect, digest

_facts = OrderedDict()
_lock = Lock()


def _sheet(key, raw):
    with _lock:
        if key in _facts:
            _facts.move_to_end(key)
            return _facts[key]
    try:
        facts = import_jobs.parse_isolated(None, "site_roles", raw, site_roles.VERSION)
    except ValueError as exc:
        raise Problem(
            422,
            str(exc),
            "원본 DXF의 단위·공통 참조·활성 시트와 한글 인코딩을 확인하세요.",
        ) from exc
    with _lock:
        _facts[key] = facts
        while len(_facts) > 64:
            _facts.popitem(last=False)
    return facts


def validate_bytes(project, files, matrix, *, inspected=None):
    checks = []
    scale = math.hypot(matrix[0], matrix[3])
    if inspected is None:
        inspected = {}
    for role, (sid, sha, key) in zip(site_lineage.ROLES, files, strict=True):
        if (role, sid, sha) in inspected:
            if role != "base":
                checks.append(inspected[role, sid, sha])
            continue
        raw = source_objects.get_blob(key)
        if hashlib.sha256(raw).hexdigest() != sha:
            raise Problem(
                503,
                "STORAGE_INTEGRITY",
                "저장 원본의 지문이 다릅니다. 원본을 복구하세요.",
            )
        if role == "base":
            inspected[role, sid, sha] = None
            continue
        facts = _sheet((project, sid, sha, site_roles.VERSION), raw)
        if not math.isclose(facts["metres_per_unit"], scale, rel_tol=1e-6):
            raise Problem(
                422,
                "CAD_UNITS_REQUIRED",
                "기준 도면의 보정 축척과 원본 단위를 확인하세요.",
            )
        checks.append(site_roles.classify(role, facts))
        inspected[role, sid, sha] = checks[-1]
    if len({c["xref"] for c in checks}) != 1:
        raise Problem(
            422, "CAD_XREF_MISMATCH", "도면별 공통 외부참조와 정합을 확인하세요."
        )
    return checks


def require_assignment(basis, records, calibration):
    if basis.get("ambiguous"):
        raise Problem(
            409,
            "SITE_AMBIGUOUS",
            "근거가 하나로 정해지지 않습니다. 분기·검토 맥락 및 도면을 확인하세요.",
        )
    if not basis.get("ids"):
        raise Problem(
            409,
            "SITE_NOT_LINKED",
            "저장된 조경 연결이 없습니다. 도면을 확인해 새 검토 판본에 연결하세요.",
        )
    ids = [r["source_version_id"] for r in records]
    expected = basis["ids"]
    if ids != expected:
        misplaced = [
            f"{site_roles.LABEL[role]}에 요청한 파일은 저장 기록의 {site_roles.LABEL[site_lineage.ROLES[expected.index(sid)]]} 자리에 있습니다."
            for role, sid in zip(site_lineage.ROLES[1:], ids[1:], strict=True)
            if sid in expected[1:] and sid != expected[site_lineage.ROLES.index(role)]
        ]
        if misplaced:
            raise Problem(
                422,
                "SITE_ROLE_CONFLICT",
                " ".join(misplaced) + " 원문 역할과 저장 연결을 대조하세요.",
            )
        raise Problem(
            409,
            "SITE_VERSION_CONFLICT",
            "저장한 역할별 도면 판본이 다릅니다. 연결된 도면으로 다시 여세요.",
        )
    if basis["calibration"] != calibration or (
        basis.get("hashes") and basis["hashes"] != [r["sha256"] for r in records]
    ):
        raise Problem(
            409,
            "SITE_BASIS_CHANGED",
            "원본 지문 또는 보정 기준이 바뀌었습니다. 다시 검토하세요.",
        )


def _files(records):
    return tuple(
        (v["source_version_id"], v["sha256"], v["storage_key"]) for v in records
    )


def _earlier_sets(db, scope, records, calibration):
    """Collect distinct past inputs only when proposing a new mapping.

    A replacement facility plan does not, on its own, undo legitimate tree
    approvals. Recheck the former sheets once, before the decision, and pin
    the verified tuples. A later read never guesses from the project library.
    """
    ids = tuple(v["source_version_id"] for v in records)
    previous = {
        tuple(d["review"]["move"]["drawing_ids"])
        for d in site_review.decisions(
            db, scope.project, scope.revision, ids[2], calibration, adopted_only=True
        )
    }
    older = []
    for earlier in sorted(previous - {ids}):
        if len(set(earlier)) != len(ids) or earlier[0] != ids[0]:
            continue
        if any(
            sid in ids and sid != selected
            for sid, selected in zip(earlier, ids, strict=True)
        ):
            continue
        try:
            sources = cad_store.sources(db, scope.project, earlier)
        except Problem as exc:
            if exc.status in (403, 404, 422):
                continue
            raise
        if (
            all(r["kind"] == "dxf" for r in sources)
            and len({r["sha256"] for r in sources}) == len(ids)
            and sum(r["size_bytes"] for r in sources) <= 120 * 1024 * 1024
        ):
            older.append(_files(sources))
    return tuple(older)


def _dependencies(db, project, entities, scope, candidate):
    # Recompute the imports and role checks. Only a new reviewed connection
    # may select a newer interpreter. Pre-link publications used reader 1.
    reader = (
        site_editions.LATEST
        if candidate
        else scope.basis.get("dependencies", {}).get("reader", site_editions.ORIGINAL)
    )
    if reader not in site_editions.READERS:
        raise Problem(409, "SITE_BASIS_CHANGED", "이 판독 버전을 확인할 수 없습니다.")
    anchors = [
        e["evidence_ids"][0]
        for e in entities
        if e.get("cad_class") == "building"
        and e["geometry"]["type"] == "polygon"
        and e["evidence_ids"]
    ]
    rows = db.execute(
        """SELECT DISTINCT i.job_id,i.adapter_version,i.request->>'mapping_profile_id' AS profile
             FROM evidence e JOIN import_inputs i ON i.project_id=e.project_id
              AND i.job_id=e.document->>'import_result_id'
            WHERE e.project_id=%s AND e.id=ANY(%s) ORDER BY i.job_id""",
        (project, anchors),
    ).fetchall()
    return {
        "reader": reader,
        "role_reader": site_roles.VERSION,
        "imports": [r["job_id"] for r in rows],
        "mapping_profiles": sorted({r["profile"] for r in rows if r["profile"]}),
        "adapter_versions": sorted({r["adapter_version"] for r in rows}),
    }


@dataclass(frozen=True)
class Inputs:
    scope: site_lineage.Scope
    records: list
    calibration: str
    matrix: tuple
    entities: list
    dependencies: dict
    candidate: bool
    earlier: tuple = ()

    @property
    def files(self):
        return _files(self.records)

    @property
    def binding(self):
        return {
            role: r["source_version_id"]
            for role, r in zip(site_lineage.ROLES[1:], self.records[1:], strict=True)
        }

    def layers(self):
        reader = self.dependencies.get("reader", site_editions.ORIGINAL)
        return site_review._layers(
            self.scope.project, self.files, self.matrix, site_editions.READERS[reader]
        )

    def recheck(self, db, actor):
        scope = self.scope
        latest = capture(
            db,
            scope.project,
            actor,
            scope.revision,
            tuple(self.binding.values()),
            scope.branch,
            scope.context,
            candidate=self.candidate,
        )
        if self != latest:
            raise Problem(
                409,
                "SITE_BASIS_CHANGED",
                "도면·보정 또는 검토 맥락이 바뀌었습니다. 다시 확인하세요.",
            )

    def inspect(self, *, diagnostics=False):
        verified = [] if self.candidate else self.scope.basis.get("verified", [])
        with site_review.slots:
            inspected = {}
            checks = validate_bytes(
                self.scope.project, self.files, self.matrix, inspected=inspected
            )
            for files in self.earlier:
                try:
                    prior = validate_bytes(
                        self.scope.project, files, self.matrix, inspected=inspected
                    )
                    site_roles.require(prior)
                except Problem as exc:
                    if exc.status == 422:
                        continue
                    raise
                if prior[0]["xref"] == checks[0]["xref"]:
                    verified.append([f[0] for f in files])
        signature = self.signature(checks)
        if not self.candidate:
            if not diagnostics:
                site_roles.require(checks)
            if self.scope.basis.get("signature", signature) != signature:
                raise Problem(
                    409,
                    "SITE_BASIS_CHANGED",
                    "판독·매핑 또는 정합 근거가 변경됐습니다. 새 판본으로 검토하세요.",
                )
        return Proof(self, checks, signature, verified)

    def signature(self, checks):
        return digest(
            [
                site_review._drawings(self.records),
                self.calibration,
                self.matrix,
                self.dependencies,
                checks,
            ]
        )


@dataclass(frozen=True)
class Proof:
    inputs: Inputs
    checks: list
    signature: str
    verified: list

    @property
    def sha(self):
        return self.fingerprint(self.inputs.scope.context)

    def fingerprint(self, context):
        # Acknowledgement of a NEW context must match the hash on subsequent
        # reads of that context, not the hash used to authorize the transition.
        identity = {**self.inputs.scope.identity(), "review_context_id": context}
        return digest([identity, self.signature, *self.verified])

    def basis(self):
        data = self.inputs
        source = data.scope.basis
        return {
            "origin": "manual" if data.candidate else source["origin"],
            "ids": [f[0] for f in data.files],
            "hashes": [f[1] for f in data.files],
            "calibration": data.calibration,
            "matrix": list(data.matrix),
            "dependencies": data.dependencies,
            "signature": self.signature,
            "verified": self.verified,
            "checks": self.checks,
            "evidence": ["review:" + data.scope.context]
            if data.candidate
            else source["evidence"],
        }


def capture(db, project, actor, revision, other, branch, context, *, candidate=False):
    # The building anchor fixes the base, calibration and frame. A caller cannot
    # substitute its own base via an ordered list or point to another project.
    records, cid, matrix, entities = site_review._context(
        db, project, actor, revision, other, include_scene=True
    )
    scope = site_lineage.resolve(db, project, actor, revision, branch, context)
    if scope.choices:
        raise Problem(409, "SITE_AMBIGUOUS", "분기와 검토 맥락을 지정해 주세요.")
    if not candidate:
        require_assignment(scope.basis, records, cid)
    earlier = _earlier_sets(db, scope, records, cid) if candidate else ()
    return Inputs(
        scope,
        records,
        cid,
        matrix,
        entities,
        _dependencies(db, project, entities, scope, candidate),
        candidate,
        earlier,
    )


def verify(project, actor, revision, other, branch, context, *, candidate=False):
    with connect() as db:
        inputs = capture(
            db, project, actor, revision, other, branch, context, candidate=candidate
        )
    proof = inputs.inspect()
    site_roles.require(proof.checks)
    return proof
