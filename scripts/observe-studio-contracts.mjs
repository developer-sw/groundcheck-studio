import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import { parse } from "yaml";

const spec = parse(readFileSync(new URL("../contracts/openapi.yaml", import.meta.url), "utf8"), { maxAliasCount: 100000 });
const prefix = spec.servers[0].url;
const requiredOperations = [
  "get_project", "get_branch", "get_context", "get_scene",
  "create_change_set", "preview_change_set", "apply_change_set",
];
const routes = Object.entries(spec.paths).flatMap(([path, methods]) =>
  Object.entries(methods).map(([method, operation]) => ({
    method: method.toUpperCase(),
    path,
    names: [...path.matchAll(/\{(\w+)\}/g)].map((match) => match[1]),
    pattern: new RegExp("^" + path.replace(/\{\w+\}/g, "([^/]+)") + "$"),
    operation,
  }))
);

const ajv = new Ajv2020({ allowUnionTypes: true });
addFormats(ajv);
const schemaId = "urn:groundcheck:openapi-schemas";
const definitionRef = (ref) => ref.replace("#/components/schemas/", "#/$defs/");
const definitions = JSON.parse(JSON.stringify(spec.components.schemas, (key, value) =>
  key === "$ref" ? definitionRef(value) : value
));
ajv.addSchema({ $id: schemaId, $defs: definitions });

function validate(schema, data, location) {
  const check = schema.$ref
    ? ajv.getSchema(schemaId + definitionRef(schema.$ref))
    : ajv.compile(schema);
  assert.ok(check, `Missing schema at ${location}`);
  if (!check(data)) {
    const error = check.errors[0];
    throw Error(`${location}${error.instancePath} ${error.message}`);
  }
}

function assertJSON(type, location) {
  assert.equal(type?.split(";")[0].trim(), "application/json", `${location} must use application/json`);
}

async function checkExchange(response, url, request) {
  const method = request.method();
  const path = url.pathname.slice(prefix.length);
  const route = routes.find((candidate) => candidate.method === method && candidate.pattern.test(path));
  assert.ok(route, `Missing OpenAPI operation for ${method} ${path}`);
  const { operation } = route;
  const parts = route.pattern.exec(path).slice(1).map(decodeURIComponent);
  const description = `${method} ${route.path} → ${response.status()}`;

  // Inspect only protocol parameters declared by this operation. Credentials stay in the browser.
  for (const parameter of operation.parameters) {
    let value;
    if (parameter.in === "path") value = parts[route.names.indexOf(parameter.name)];
    if (parameter.in === "query") value = url.searchParams.get(parameter.name);
    if (parameter.in === "header") value = await request.headerValue(parameter.name);
    const location = `${description} request ${parameter.in} ${parameter.name}`;
    if (value == null) {
      assert.ok(!parameter.required, `Missing ${location}`);
    } else {
      validate(parameter.schema, parameter.schema.type === "integer" ? Number(value) : value, location);
    }
  }
  if (operation.requestBody) {
    assertJSON(await request.headerValue("content-type"), description + " request");
    validate(operation.requestBody.content["application/json"].schema, request.postDataJSON(), description + " request body");
  } else {
    assert.equal(request.postData(), null, `${description} unexpected request body`);
  }
  const contract = operation.responses[String(response.status())];
  assert.ok(contract, description + " undeclared status");
  const headers = response.headers();
  assertJSON(headers["content-type"], description + " response");
  const body = await response.json();
  validate(contract.content["application/json"].schema, body, description + " response body");
  for (const [name, declaration] of Object.entries(contract.headers ?? {})) {
    const value = headers[name.toLowerCase()];
    if (value !== undefined || declaration.required) {
      validate(declaration.schema, value, description + " response header " + name);
    }
  }
  if (operation.operationId === "get_branch" && response.ok()) {
    assert.equal(headers.etag, `"${body.branch_version}"`, description + " branch ETag");
  }
  return response.ok() ? operation.operationId : null;
}

/** Attach before navigation, then await verify() after the visible drag/save flow. */
export async function observeStudioContracts(page, required = requiredOperations, { navigates = false } = {}) {
  const exchanges = [];
  const errors = [];
  function observe(response) {
    const url = new URL(response.url());
    if (!url.pathname.startsWith(prefix + "/") || response.request().method() === "OPTIONS") return;
    exchanges.push(checkExchange(response, url, response.request()).catch((error) => { errors.push(error); }));
  }
  // Project creation navigates as soon as the browser consumes the response.
  // In this suite inspect the real server reply before passing it on to the browser.
  const pattern = "**/api/v1/**";
  async function relay(route) {
    const reply = await route.fetch();
    try {
      exchanges.push(await checkExchange(reply, new URL(route.request().url()), route.request()));
    } catch (error) {
      errors.push(error);
    }
    await route.fulfill({ response: reply });
  }
  if (navigates) await page.route(pattern, relay);
  else page.on("response", observe);
  return {
    async verify() {
      if (navigates) await page.unroute(pattern, relay);
      else page.off("response", observe);
      const operations = new Set((await Promise.all(exchanges)).filter(Boolean));
      if (errors.length) throw Error(errors.map((error) => error.message).join("\n"));
      const missing = required.filter((name) => !operations.has(name));
      assert.equal(missing.length, 0, `No successful browser exchange for ${missing.join(", ")}`);
      return [...operations].sort();
    },
  };
}
