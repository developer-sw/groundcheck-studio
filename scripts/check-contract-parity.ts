import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import type { Domain } from "@groundcheck/contracts";

const root = new URL("../", import.meta.url);
const read = (file: string) => JSON.parse(readFileSync(new URL(file, root), "utf8"));
const schema = read("contracts/domain.schema.json");
const ajv = new Ajv2020({ allowUnionTypes: true });
addFormats(ajv);
ajv.addSchema(schema);

function fixture<K extends keyof Domain>(file: string, name: K): Domain[K] {
  const validate = ajv.compile<Domain[K]>({ $ref: schema.$id + "#/$defs/" + name });
  const input: unknown = read("fixtures/" + file);
  if (!validate(input)) throw Error(ajv.errorsText(validate.errors));
  return input;
}

const bundle = fixture("demo_bundle.json", "DemoBundle");
const change = fixture("change_set.json", "ChangeSet");
const deltas = new Map<string, Domain["Vec3"]>();
for (const command of change.commands) {
  assert.equal(command.type, "translate_entity");
  if (command.type === "translate_entity") deltas.set(command.entity_id, command.delta_m);
}
function vertices(geometry: Domain["SceneGeometry"]): Domain["Vec2"][] {
  switch (geometry.type) {
    case "point": return [geometry.coordinates];
    case "polyline": return geometry.coordinates;
    case "polygon": return geometry.rings.flat();
  }
}
const positions = bundle.scene.entities.map(({ entity_id, vertical, geometry }) => {
  const [dx, dy, dz] = deltas.get(entity_id) ?? [0, 0, 0];
  const z = vertical.z_min_m;
  return [entity_id, vertical.status, vertices(geometry).map(([x, y]) =>
    [x + dx, z === null ? null : z + dz, -(y + dy)]
  )];
});
const python = process.env.PYTHON || "python";
const expected = JSON.parse(execFileSync(python, [fileURLToPath(new URL("scripts/contract-projection.py", root))], { encoding: "utf8" }));
// Serialize JS -0 as JSON zero before comparing with the Python projection.
assert.deepEqual(JSON.parse(JSON.stringify({ context: bundle.review_context, positions })), expected);
console.log(`TS/Python agree on ${positions.length} entity projections, ${deltas.size} translations and the review context.`);

// Exercise the wire boundary independently in AJV and the Python backend's schema dialect.
// The price exceeds the safe integer range of a JS number and must survive as decimal text.
const rate: Domain["CostInputLine"] = {
  line_id: "rate_1", category: "wrong_order", inclusion_key: "order-1", scope: "garden-A",
  included_scope: "Material only, excluding installation and returns",
  quantity: "1", unit: "EA", unit_price: "9007199254740993.000001", price_unit: "EA",
  currency: "KRW", as_of: "2026-12-08", state: "known", provenance_id: "prov_1", recovers_line_id: null,
};
const branchBasis: Domain["BranchImpactBasis"] = {
  project_id: bundle.branch.project_id, branch_id: bundle.branch.branch_id,
  branch_version: bundle.branch.branch_version, active_impact_basis_version_id: null,
};
const impact: Domain["CreateChangeImpactRun"] = {
  change_set_id: "changes", preview_id: "preview", payload_sha256: "a".repeat(64),
  candidate_sha256: "b".repeat(64), base_review_context_id: "base", candidate_review_context_id: "candidate",
  impact_basis_version_id: "basis", base_quantity_run_id: "base-q", candidate_quantity_run_id: "candidate-q",
};
const asBuilt: Domain["CreateAsBuiltReview"] = {
  branch_id: "branch_main", approval_id: "approval", review_context_id: "review",
  mapping_id: "submission", impact_basis_version_id: null, field_decision_ids: [],
};
const cases: { name: keyof Domain; value: unknown; valid: boolean }[] = [
  { name: "CreateAsBuiltReview", value: asBuilt, valid: true },
  { name: "CreateAsBuiltReview", value: { ...asBuilt, approval_id: "" }, valid: false },
  { name: "DecideFieldChange", value: { revision_id: "r1", status: "submitted", reason: "검토 요청" }, valid: true },
  { name: "DecideFieldChange", value: { revision_id: "r1", status: "reported_done", reason: "작업 신고" }, valid: false },
  { name: "ReviewAsBuiltFinding", value: { state: "resolved", reason: "수정본 확인", assignee: null }, valid: true },
  { name: "ReviewAsBuiltFinding", value: { state: "resolved", reason: "수정본 확인", assignee: null, status: "pass" }, valid: false },
  { name: "CreateChangeImpactRun", value: impact, valid: true },
  { name: "CreateChangeImpactRun", value: { ...impact, candidate_sha256: "short" }, valid: false },
  { name: "CreateChangeImpactRun", value: { ...impact, economic_scenario: { early_scope: "all" } }, valid: false },
  { name: "AiProviderConfig", value: { provider: "anthropic", model: null, issue: "AI_NOT_CONFIGURED",
    team_limit_usd: null, estimated_spent_usd: "0.00065", held_usd: "0.308", available_usd: null }, valid: true },
  { name: "AiProviderConfig", value: { provider: "anthropic", model: null, issue: null,
    team_limit_usd: 35.0, estimated_spent_usd: "0", held_usd: "0", available_usd: null }, valid: false },
  { name: "Branch", value: bundle.branch, valid: true },
  { name: "Branch", value: { ...bundle.branch, active_impact_basis_version_id: null }, valid: false },
  { name: "BranchImpactBasis", value: branchBasis, valid: true },
  { name: "CostInputLine", value: rate, valid: true },
  { name: "CostInputLine", value: { ...rate, state: "unknown", unit_price: null }, valid: true },
  { name: "CostInputLine", value: { ...rate, quantity: "-1" }, valid: false },
  { name: "CostInputLine", value: { ...rate, unit_price: 100 }, valid: false },
  { name: "CostInputLine", value: { ...rate, unit_price: "0.0000001" }, valid: false },
];
const decisions = cases.map(({ name, value }) =>
  ajv.compile({ $ref: schema.$id + "#/$defs/" + name })(value),
);
assert.deepEqual(decisions, cases.map(({ valid }) => valid));
const pythonDecisions = execFileSync(
  python, [fileURLToPath(new URL("scripts/contract-projection.py", root)), "--validate-batch"],
  { input: JSON.stringify(cases), encoding: "utf8" },
);
assert.deepEqual(JSON.parse(pythonDecisions), decisions);
console.log(`TS/Python agree on ${cases.length} contract cases.`);
