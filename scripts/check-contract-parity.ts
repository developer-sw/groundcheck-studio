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
