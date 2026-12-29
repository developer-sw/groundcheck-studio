import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import type { Domain, operations } from "@groundcheck/contracts";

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

// Synthetic CAD paths and coordinates. Type-check the generated HTTP operation as
// well as validating both directions of its JSON payload in AJV and Python.
type TreeApi = operations["review_tree_move"];
const light = {
  mode: "date", day: "2026-05-01", minute: 600, latitude: 37, longitude: 127,
  timezone: "Asia/Seoul", north_deg: 30, basis: "custom",
} satisfies Domain["TreeMove"]["light"];
const treeMove: Domain["TreeMove"] = {
  branch_id: bundle.branch.branch_id, base_review_context_id: bundle.review_context.review_context_id,
  base_scene_revision_id: bundle.scene.scene_revision_id, calibration_id: "frame_2",
  drawing_ids: ["base", "green", "trees", "beds", "facilities"], path: "garden/row[2]/tree",
  label: "간격 검토", delta_m: [0.125, -0.5], light, days: [light.day], inverse_of: null,
};
const preview: TreeApi["requestBody"]["content"]["application/json"] = {
  move: treeMove, action: "preview", reason: "", preview_sha256: null,
};
const day: Domain["TreeDay"] = {
  day: light.day, clear: 400, blocked: 200, night: 0, unknown: 0, opened: [], closed: [],
};
const before: Domain["TreeReading"] = {
  xy: [2, 3], walls: [{ entity_id: "hall", label: "회관", xy: [2, 5], distance_m: 2 }],
  crown_gap_m: null, symbol_gap_m: 1.5, neighbors: [], plots: [],
  passage: { width_m: null, xy: null, missing: ["통행 경계"] },
  ray: { state: "clear", hit: null, passed: [], ties: [], reason: null },
  daily: [day], blocked_reasons: [],
};
const after: Domain["TreeReading"] = {
  ...before, xy: [2.125, 2.5], walls: [{ ...before.walls[0], xy: [2.125, 5], distance_m: 2.5 }],
  symbol_gap_m: 2, daily: [{ ...day, opened: [480], closed: [1079] }],
  plots: [{ drawing: "beds", path: "bed/1", kind: "groundcover", label: "지피", distance_m: -0.1, overlap_m2: null }],
};
const repairedPlot: Domain["TreePlot"] = {
  ...after.plots[0],
  boundary_review: { source_arc_count: 2, source_distance_m: 0.0001 },
};
const arcArea: Domain["SiteArea"] = {
  path: "bed/1", drawing: "planting", kind: "groundcover", label: "지피",
  polygons: [], area_m2: null, display_m2: 0, quantity: null, unit: null,
  spec: null, height_m: null, refs: [], repaired: true,
  source_arcs: [[0, 0, 1, 0, Math.PI], [0, 0, -1, 0, Math.PI]],
};
const review: Domain["TreeReview"] = {
  move: treeMove, source_xy: [1, 3], start_xy: before.xy, target_xy: after.xy, previous_id: "move_1",
  comparison: { before, after }, basis_sha256: "c".repeat(64), preview_sha256: "d".repeat(64),
};
const apply: typeof preview = { ...preview, action: "apply", reason: "외벽과 거리 확보", preview_sha256: review.preview_sha256 };
const decision: Domain["TreeDecision"] = {
  id: "move_2", review, action: "apply", reason: apply.reason, actor: "reviewer", created_at: "2026-05-01T00:00:00Z",
};
const result: TreeApi["responses"][200]["content"]["application/json"] = { review, decision: null, receipt: null };
const applied: typeof result = {
  review, decision, receipt: {
    receipt_id: "receipt_2", change_set_id: decision.id, scene_revision_id: "scene_2",
    review_context_id: "review_2", branch_version: 2, job_ids: [], event_sequence: 2,
  },
};
const conflict: TreeApi["responses"][409]["content"]["application/json"] = {
  code: "STALE_PREVIEW", message: "비교 기준 변경", request_id: "req_2", retryable: false, details: [],
};
const treeChange: Domain["ChangeSet"] = {
  change_set_id: decision.id, branch_id: treeMove.branch_id, project_id: "synthetic",
  base_review_context_id: treeMove.base_review_context_id, base_scene_revision_id: treeMove.base_scene_revision_id,
  origin: "tree_review", reason: decision.reason, commands: [], evidence_ids: [], tree_move: decision,
}
const { tree_move: _tree, ...noTree } = treeChange;
type ReviewLink = operations["review_landscape_binding"];
const landscapeLink: ReviewLink["requestBody"]["content"]["application/json"] = {
  action: "connect", branch_id: treeMove.branch_id, base_review_context_id: treeMove.base_review_context_id,
  binding: { green: "plan", primary: "trees", planting: "beds", facility: "equipment" },
  proof_sha256: "a".repeat(64), reason: "원문 표제와 본문 확인",
};
const linkedReceipt: ReviewLink["responses"][200]["content"]["application/json"] = {
  project_id: "project_a", scene_revision_id: treeMove.base_scene_revision_id,
  branch_id: landscapeLink.branch_id, prior_context_id: landscapeLink.base_review_context_id,
  receipt_id: "ack", review_context_id: "ctx-next", branch_version: 2, action: "connect",
  proof_sha256: "b".repeat(64),
};
const connection: operations["get_landscape_binding"]["responses"][200]["content"]["application/json"] = {
  project_id: "project_a", scene_revision_id: treeMove.base_scene_revision_id,
  status: "unproven", code: "SITE_NOT_LINKED", message: "근거 확인 필요",
};
const cases: { name: keyof Domain; value: unknown; valid: boolean }[] = [
  { name: "SiteConnection", value: connection, valid: true },
  { name: "SiteConnection", value: { ...connection, status: "empty" }, valid: false },
  { name: "SiteLinkRequest", value: landscapeLink, valid: true },
  { name: "SiteLinkRequest", value: { ...landscapeLink, proof_sha256: "short" }, valid: false },
  { name: "SiteLinkRequest", value: { ...landscapeLink, binding: { primary: "trees" } }, valid: false },
  { name: "SiteLinkRequest", value: { ...landscapeLink, force: true }, valid: false },
  { name: "SiteLinkResponse", value: linkedReceipt, valid: true },
  { name: "SiteLinkResponse", value: connection, valid: true },
  { name: "SiteLinkResponse", value: { ...linkedReceipt, ...connection }, valid: false },
  { name: "ChangeSet", value: treeChange, valid: true },
  { name: "ChangeSet", value: noTree, valid: false },
  { name: "ChangeSet", value: { ...noTree, origin: "manual" }, valid: false },
  { name: "ChangeSet", value: { ...treeChange, origin: "manual" }, valid: false },
  { name: "TreeMoveRequest", value: preview, valid: true },
  { name: "TreeMoveRequest", value: apply, valid: true },
  { name: "TreeMoveRequest", value: { ...apply, action: "hold" }, valid: true },
  { name: "TreeMoveRequest", value: { ...apply, action: "discard" }, valid: true },
  { name: "TreeMoveRequest", value: { ...preview, move: {
    ...treeMove, inverse_of: decision.id, delta_m: [-0.125, 0.5], days: [],
    light: { mode: "fixed", azimuth_deg: 180, elevation_deg: 45 },
  } }, valid: true },
  { name: "TreeMoveRequest", value: { ...apply, preview_sha256: "short" }, valid: false },
  { name: "TreeMoveRequest", value: { ...preview, action: "overwrite" }, valid: false },
  ...[
    { path: "" }, { base_scene_revision_id: "" }, { drawing_ids: treeMove.drawing_ids.slice(1) },
    { delta_m: [1, 2, 3] }, { delta_m: ["0.125", 0] }, { target_xy: after.xy },
    { light: { ...light, minute: 1440 } }, { light: { ...light, elevation_deg: 45 } },
    { days: [light.day, light.day] }, { days: ["2026-02-30"] },
  ].map(fields => ({
    name: "TreeMoveRequest" as const, value: { ...preview, move: { ...treeMove, ...fields } }, valid: false,
  })),
  { name: "TreeResult", value: result, valid: true },
  { name: "TreeResult", value: applied, valid: true },
  { name: "TreeResult", value: { ...result, decision: { ...decision, action: "hold" } }, valid: true },
  { name: "TreeResult", value: { ...result, decision: { ...decision, action: "preview" } }, valid: false },
  { name: "TreeResult", value: { ...applied, receipt: { ...applied.receipt, branch_version: 0 } }, valid: false },
  { name: "TreeResult", value: { ...result, review: { ...review, source_xy: null } }, valid: false },
  { name: "TreeResult", value: { ...result, review: { ...review, comparison: { before } } }, valid: false },
  { name: "TreeReading", value: { ...after, crown_gap_m: "unknown" }, valid: false },
  { name: "TreeReading", value: { ...after, plots: [repairedPlot] }, valid: true },
  { name: "TreePlot", value: { ...repairedPlot, boundary_review: { source_arc_count: 0, source_distance_m: null } }, valid: true },
  { name: "TreePlot", value: { ...repairedPlot, boundary_review: { source_arc_count: 5 } }, valid: false },
  { name: "TreePlot", value: { ...repairedPlot, source_arcs: arcArea.source_arcs }, valid: false },
  { name: "SiteArea", value: arcArea, valid: true },
  { name: "SiteArea", value: { ...arcArea, source_arcs: [[0, 0, 1, 0]] }, valid: false },
  { name: "TreeDay", value: { ...day, opened: [479] }, valid: false },
  { name: "TreeDay", value: { ...day, closed: [1080] }, valid: false },
  { name: "Error", value: conflict, valid: true },
  { name: "Error", value: { ...conflict, retryable: "false" }, valid: false },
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
