import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { setTimeout as delay } from 'node:timers/promises';
import { chromium } from 'playwright';
import { observeStudioContracts } from './observe-studio-contracts.mjs';

// Exercise the seeded local Compose project with real pointer events and an actual API restart.
const baseURL = 'http://127.0.0.1:5173';
const project = '/api/v1/projects/project_demo';
const tree = 'tree_001';
const evidence = '.local/acceptance';
mkdirSync(evidence, { recursive: true });
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
});

function selectedButton(page, id) {
  return page.locator('button[data-entity-id="' + id + '"]');
}
async function selected(page) {
  await page.waitForFunction(id =>
    ['plan', 'model'].every(view => document.querySelector('[data-testid="' + view + '"]').dataset.selected === id)
    && document.querySelector('[data-testid=inspector]').dataset.entityId === id
    && document.querySelector('button[aria-pressed=true][data-entity-id]')?.dataset.entityId === id, tree);
}
async function snapshot(page) {
  const read = async path => {
    const response = await page.request.get(project + path);
    assert.equal(response.status(), 200);
    return response.json();
  };
  const branch = await read('/branches/branch_main');
  const context = await read('/contexts/' + branch.active_review_context_id);
  const scene = await read('/scenes/' + context.scene_revision_id);
  assert.equal(branch.head_revision_id, scene.scene_revision_id);
  return { branch, context, scene };
}
function coordinates(state) {
  return state.scene.entities.find(item => item.entity_id === tree).geometry.coordinates;
}
async function planTarget(page, xy) {
  return page.getByTestId('plan').evaluate((el, [x, y]) => {
    const rect = el.getBoundingClientRect(), scale = Number(el.dataset.scale);
    return { x: rect.left + Number(el.dataset.originX) + x * scale,
      y: rect.top + Number(el.dataset.originY) - y * scale, scale };
  }, xy);
}
async function drag(page, xy, [dx, dy]) {
  const point = await planTarget(page, xy);
  await page.mouse.move(point.x, point.y);
  await page.mouse.down();
  await page.mouse.move(point.x + dx * point.scale, point.y - dy * point.scale, { steps: 16 });
  await page.mouse.up();
}
async function pickInModel(page, xy) {
  await selectedButton(page, tree).click();
  await page.waitForFunction(([x, y]) => {
    const anchor = document.querySelector('[data-testid=model] [data-anchor-xyz]')?.dataset.anchorXyz.split(',').map(Number);
    return anchor && Math.abs(anchor[0] - x) < 0.001 && Math.abs(anchor[1] - y) < 0.001;
  }, xy);
  const point = await page.locator('[data-testid=model] .map-caption').evaluate(el => {
    const rect = el.closest('.viewport').getBoundingClientRect();
    return [rect.left + Number(el.dataset.screenX), rect.top + Number(el.dataset.screenY)];
  });
  await selectedButton(page, 'tree_002').click();
  await page.mouse.click(...point);
  await selected(page);
  return point;
}
async function version(page, expected) {
  await page.waitForFunction(n => Number(document.querySelector('[data-testid=branch-version]')?.dataset.version) === n, expected);
}
async function restored(page, expected) {
  await page.reload();
  await version(page, expected.branch.branch_version);
  assert.deepEqual(await snapshot(page), expected);
  await pickInModel(page, coordinates(expected));
  const xy = await page.getByTestId('inspector').evaluate(el => [Number(el.dataset.x), Number(el.dataset.y)]);
  assert.deepEqual(xy, coordinates(expected));
}

try {
  const context = await browser.newContext({ baseURL, viewport: { width: 1520, height: 960 } });
  context.setDefaultTimeout(30000);
  const page = await context.newPage(), other = await context.newPage();
  page.on('pageerror', err => console.error('Browser error:', err.message));
  const audit = await observeStudioContracts(page);
  await Promise.all([page.goto('/?project=project_demo'), other.goto('/?project=project_demo')]);
  const before = await snapshot(page), original = coordinates(before);
  await version(other, before.branch.branch_version);
  const originalPick = await pickInModel(page, original);
  await selectedButton(page, 'tree_002').click();
  const point = await planTarget(page, original);
  await page.mouse.click(point.x, point.y);
  await selected(page);
  const target = original[1] < 32 ? [34, 35] : [30, 30];
  const applied = page.waitForResponse(r => r.url().endsWith('/apply') && r.request().method() === 'POST');
  await drag(page, original, target.map((n, i) => n - original[i]));
  const response = await applied;
  assert.equal(response.status(), 200);
  const receipt = await response.json();
  await version(page, before.branch.branch_version + 1);
  const after = await snapshot(page), saved = coordinates(after);
  assert.equal(receipt.scene_revision_id, after.scene.scene_revision_id);
  assert.equal(receipt.review_context_id, after.context.review_context_id);
  assert.equal(receipt.branch_version, after.branch.branch_version);
  assert.ok(saved.every((n, i) => Math.abs(n - target[i]) < 0.7), 'Drag must move the server geometry to the pointer target');
  const movedPick = await pickInModel(page, saved);
  assert.ok(Math.hypot(movedPick[0]-originalPick[0], movedPick[1]-originalPick[1]) > 2);
  assert.deepEqual(await page.getByTestId('save-state').innerText(), '저장됨');
  await page.screenshot({ path: evidence + '/studio.png' });

  // A second editor still sees the old branch. The failed drag must restore the winning edit.
  await drag(other, original, [-3, 2]);
  await other.getByRole('alert').waitFor();
  await version(other, after.branch.branch_version);
  assert.deepEqual(await snapshot(other), after);
  const conflict = await other.getByRole('alert').innerText();
  await restored(page, after);
  execFileSync('docker', ['compose', 'restart', 'api'], { stdio: 'inherit' });
  let ready = false;
  for (let i = 0; i < 60; i++) {
    const health = await fetch(baseURL + '/api/v1/health').catch(() => null);
    if (health?.ok) { ready = true; break; }
    await delay(500);
  }
  assert.ok(ready, 'API must recover after restart');
  await restored(page, after);
  const operations = await audit.verify();
  const result = { browser: browser.version(), entity: tree, original, saved, initialContext: before.context.review_context_id,
    receipt, originalPick, movedPick, operations, conflict, reload: true, apiRestart: true };
  writeFileSync(evidence + '/result.json', JSON.stringify(result, null, 2));
  console.log(result);
} finally {
  await browser.close();
}
