import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { randomUUID } from 'node:crypto';
import { chromium } from 'playwright';
import { observeStudioContracts } from './observe-studio-contracts.mjs';

// All writes target a project created by this run. Compare the existing demo branch before/after.
const baseURL = 'http://127.0.0.1:5173';
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
});
const context = await browser.newContext({ baseURL, viewport: {width: 1500, height: 1000} });
context.setDefaultTimeout(20000);
const page = await context.newPage();
const operations = [
  'list_projects', 'create_project', 'get_membership', 'update_project', 'set_member',
  'get_catalog', 'create_change_set', 'preview_change_set', 'apply_change_set',
  'propose_undo', 'latest_receipt', 'get_scene',
];
const audit = await observeStudioContracts(page, operations, { navigates: true });
const evidence = '.local/acceptance';
mkdirSync(evidence, {recursive: true});
const name = '편집 검증 ' + randomUUID().slice(0, 8);
let project, revision, entityId;
const steps = [];
const dimensions = [];
const button = name => page.getByRole('button', {name, exact:true});
async function read(path) {
  const response = await context.request.get('/api/v1/projects/' + path);
  assert.equal(response.status(), 200, path);
  return response.json();
}
async function current() {
  const branch = await read(project + '/branches/branch_main');
  const state = await read(project + '/scenes/' + branch.head_revision_id);
  return {branch, state, entity: state.entities.find(e => e.entity_id === entityId)};
}
async function version(n) {
  await page.waitForFunction(v => Number(document.querySelector('[data-testid=branch-version]')?.dataset.version) === v, n);
}
async function apply(label, operation) {
  const [reply] = await Promise.all([
    page.waitForResponse(r => r.request().method() === 'POST' &&
      (r.url().endsWith('/apply') || (r.url().includes('/change-sets') && !r.ok()))),
    operation(),
  ]);
  assert.equal(reply.status(), 200, label + ': ' + await reply.text());
  const receipt = await reply.json();
  assert.equal(receipt.branch_version, ++revision);
  await version(revision);
  await page.waitForFunction(() => document.querySelector('[data-testid=save-state]')?.textContent === '저장됨');
  steps.push({label, version:revision, receipt:receipt.receipt_id, context:receipt.review_context_id});
  return current();
}
async function openEditor() {
  const details = page.locator('details.editor');
  const open = await details.evaluate(el => el.open);
  if (!open) await details.locator('summary').click();
}

function closeTo(actual, expected, tolerance, label) {
  assert.ok(
    Math.abs(actual - expected) <= tolerance,
    `${label}: expected ${expected} ±${tolerance}, got ${actual}`,
  );
}

function footprint(entity) {
  const [a, b, c, d, last] = entity.geometry.rings[0];
  assert.deepEqual(last, a);
  const lengthVector = [b[0] - a[0], b[1] - a[1]];
  const widthVector = [c[0] - b[0], c[1] - b[1]];
  const length = Math.hypot(...lengthVector),
    width = Math.hypot(...widthVector);
  closeTo(
    lengthVector[0] * widthVector[0] + lengthVector[1] * widthVector[1],
    0,
    1e-8,
    'right angle',
  );
  closeTo(
    Math.hypot(c[0] - d[0], c[1] - d[1]),
    length,
    1e-8,
    'opposite length',
  );
  closeTo(Math.hypot(d[0] - a[0], d[1] - a[1]), width, 1e-8, 'opposite width');
  return {
    length,
    width,
    center: [(a[0] + c[0]) / 2, (a[1] + c[1]) / 2],
    angle: (Math.atan2(lengthVector[1], lengthVector[0]) * 180) / Math.PI,
  };
}

// Measure the actually painted facility. The empty scene has exactly one tan
// polygon (plan) and one green selected top face (model). Isolate its solid
// fill so outlines, anti-aliasing and the sides of the 3D slab do not count.
async function renderedFace(view, label) {
  const canvas = page.getByTestId(view).locator('canvas').first();
  const png = await canvas.screenshot({
    path: evidence + '/facility-' + label + '-' + view + '.png',
    style:
      '.map-caption, .map-tools, .scale-bar, .axis-legend { visibility:hidden !important; }',
  });
  const face = await page.evaluate(
    async ({ image, view }) => {
      const bitmap = new Image();
      bitmap.src = 'data:image/png;base64,' + image;
      await bitmap.decode();
      const buffer = document.createElement('canvas');
      buffer.width = bitmap.width;
      buffer.height = bitmap.height;
      const ctx = buffer.getContext('2d');
      ctx.drawImage(bitmap, 0, 0);
      const pixels = ctx.getImageData(0, 0, buffer.width, buffer.height).data;
      const counts = new Map();
      for (let i = 0; i < pixels.length; i += 4) {
        const r = pixels[i],
          g = pixels[i + 1],
          b = pixels[i + 2];
        if (
          view === 'plan'
            ? r > g + 14 && g > b + 6
            : r > 105 && g > r + 10 && g > b + 35
        ) {
          const color = (r << 16) | (g << 8) | b;
          counts.set(color, (counts.get(color) ?? 0) + 1);
        }
      }
      const [color, area] = [...counts].sort((a, b) => b[1] - a[1])[0] ?? [];
      if (!area || area < 120)
        throw Error(view + ' did not paint a measurable facility face');
      const corners = [],
        scores = [-Infinity, -Infinity, -Infinity, -Infinity];
      let sumX = 0,
        sumY = 0;
      for (let i = 0; i < pixels.length; i += 4) {
        if (
          ((pixels[i] << 16) | (pixels[i + 1] << 8) | pixels[i + 2]) !==
          color
        )
          continue;
        const x = (i / 4) % buffer.width,
          y = Math.floor(i / 4 / buffer.width);
        sumX += x;
        sumY += y;
        // For the fixed 30° test rotation these diagonals pick four distinct
        // corners in TL, TR, BR, BL order in both orthographic views.
        [-x - y, x - y, x + y, -x + y].forEach((score, k) => {
          if (score > scores[k]) {
            scores[k] = score;
            corners[k] = [x, y];
          }
        });
      }
      const edge = (i, j) =>
        Math.hypot(
          corners[i][0] - corners[j][0],
          corners[i][1] - corners[j][1],
        );
      return {
        lengthPx: (edge(0, 1) + edge(2, 3)) / 2,
        widthPx: (edge(1, 2) + edge(3, 0)) / 2,
        centerPx: [sumX / area, sumY / area],
        areaPx: area,
      };
    },
    { image: png.toString('base64'), view },
  );
  return face;
}

async function measure(label, entity, length, width) {
  const model = footprint(entity);
  assert.equal(entity.footprint_mode, 'catalog_rectangle');
  for (const [key, expected] of [
    ['length', length],
    ['width', width],
  ]) {
    closeTo(model[key], expected, 1e-8, 'server ' + key);
    assert.equal(
      entity.properties.find((p) => p.key === key + '_m').value,
      expected,
    );
  }
  closeTo(model.angle, 30, 1e-8, 'server rotation');
  const plan = await renderedFace('plan', label);
  const three = await renderedFace('model', label);
  const scale = Number(
    await page.getByTestId('plan').getAttribute('data-scale'),
  );
  closeTo(plan.lengthPx, length * scale, 6, 'Konva length (px)');
  closeTo(plan.widthPx, width * scale, 6, 'Konva width (px)');
  const base = dimensions[0];
  if (base) {
    for (let i = 0; i < 2; i++) {
      closeTo(model.center[i], base.model.center[i], 1e-8, 'canonical center');
      closeTo(
        three.centerPx[i],
        base.three.centerPx[i],
        2,
        '3D face center (px)',
      );
      closeTo(
        plan.centerPx[i],
        base.plan.centerPx[i],
        2,
        'plan face center (px)',
      );
    }
    // The orthographic camera and angle are fixed. The projected length and
    // width of each independent edge must scale with the matching model edge.
    closeTo(
      three.lengthPx,
      (base.three.lengthPx * length) / base.model.length,
      5,
      'WebGL projected length (px)',
    );
    closeTo(
      three.widthPx,
      (base.three.widthPx * width) / base.model.width,
      5,
      'WebGL projected width (px)',
    );
  }
  dimensions.push({ label, model, plan, three });
}

async function resize(key, value) {
  await openEditor();
  await page.getByLabel('속성 키').selectOption(key);
  assert.ok(
    await page
      .getByLabel('값 상태')
      .locator('option[value=unknown]')
      .isDisabled(),
  );
  await page.getByLabel('속성 값').fill(String(value));
  return apply(key + ' ' + value + ' m', () => button('속성 저장').click());
}
try {
  const demoBefore = await read('project_demo/branches/branch_main');
  await page.goto('/');
  await page.getByLabel('이름 검색').fill('Demo Apartment A');
  await page.locator('[data-project-id=project_demo]').waitFor();
  await page.getByLabel('프로젝트 이름', { exact: true }).fill(name);
  await button('프로젝트 만들기').click();
  await page.waitForURL(url => url.searchParams.has('project'));
  project = new URL(page.url()).searchParams.get('project');
  assert.notEqual(project, 'project_demo');
  await page.getByRole('link', { name: '스튜디오 열기', exact: true }).click();
  revision = 1;
  await version(revision);
  assert.equal((await current()).state.entities.length, 0);
  assert.equal((await read(project + '/membership')).role, 'owner');

  await button('프로젝트 설정').click();
  await page.getByLabel('프로젝트 이름', { exact: true }).fill(name + ' 수정');
  await button('메타데이터 저장').click();
  await page.getByText('프로젝트 정보를 저장했습니다.').waitFor();
  await page.getByLabel('사용자 ID').fill('local-viewer');
  await page.getByLabel('멤버 역할').selectOption('viewer');
  await button('역할 저장').click();
  await page.getByText('역할을 저장했습니다.').waitFor();
  await button('프로젝트 설정').click();
  assert.equal((await read(project)).name, name + ' 수정');

  await button('카탈로그').click();
  await page.getByLabel('카탈로그 검색').fill('휴게');
  await page.locator('button[data-catalog-item-id=catalog_facility_demo]').click();
  const plan = page.getByTestId('plan');
  const rect = await plan.boundingBox();
  await page.mouse.click(rect.x + rect.width * .51, rect.y + rect.height * .42);
  assert.equal((await current()).state.entities.length, 0, 'Placement preview must be transient');
  const added = await apply('카탈로그 배치', () => button('배치 확정').click());
  assert.equal(added.state.entities.length, 1);
  const item = added.state.entities[0];
  entityId = item.entity_id;
  assert.equal(item.catalog_item_id, 'catalog_facility_demo');
  assert.equal(item.geometry.type, 'polygon');
  assert.deepEqual([item.vertical.status,item.vertical.z_min_m,item.vertical.z_max_m], ['unknown',null,null]);
  await page.waitForFunction(id => ['model','plan'].every(v =>
    document.querySelector('[data-testid='+v+']')?.dataset.selected === id), entityId);
  const caption = page.locator('[data-testid=model] [data-anchor-xyz]');
  const projected = await caption.evaluate(el => {
    const box = el.closest('.viewport').getBoundingClientRect();
    return { xyz: el.dataset.anchorXyz.split(',').map(Number),
      click: [box.left + Number(el.dataset.screenX), box.top + Number(el.dataset.screenY)] };
  });
  const ring = item.geometry.rings[0];
  for (const axis of [0, 1]) {
    const values = ring.map(p => p[axis]);
    assert.ok(Math.abs(projected.xyz[axis] - (Math.min(...values) + Math.max(...values)) / 2) < 1e-6);
  }
  const planBox = await plan.boundingBox();
  await page.mouse.click(planBox.x + 6, planBox.y + 6);
  await page.waitForFunction(() => !document.querySelector('[data-testid=model]').dataset.selected);
  await page.mouse.click(...projected.click);
  await page.waitForFunction(id => document.querySelector('[data-testid=inspector]').dataset.entityId === id, entityId);
  await page.reload();
  await version(revision);
  await page.locator('button[data-entity-id="'+entityId+'"]').click();
  assert.deepEqual((await current()).entity, item);

  const moved = await apply('평면 이동', async () => {
    const center = item.geometry.rings[0].slice(0,4).reduce(([x,y],[a,b])=>[x+a/4,y+b/4],[0,0]);
    const point = await plan.evaluate((el,[x,y])=>{
      const box = el.getBoundingClientRect(), s=Number(el.dataset.scale);
      return [box.left+Number(el.dataset.originX)+x*s, box.top+Number(el.dataset.originY)-y*s];
    },center);
    await page.mouse.move(...point); await page.mouse.down();
    await page.mouse.move(point[0]+18, point[1]-12, {steps:10}); await page.mouse.up();
  });
  assert.notDeepEqual(moved.entity.geometry, item.geometry);
  await openEditor();
  await page.getByLabel('회전 각도').fill('30');
  const rotated = await apply('회전', () => button('회전 적용').click());
  assert.notDeepEqual(rotated.entity.geometry, moved.entity.geometry);
  await measure('rotated',rotated.entity,5,3);
  const longer=await resize('length_m',8);
  await measure('longer',longer.entity,8,3);
  const wider=await resize('width_m',6);
  await measure('wider',wider.entity,8,6);
  await page.reload();
  await version(revision);
  assert.deepEqual((await current()).entity,wider.entity);
  await measure('resized-reloaded',wider.entity,8,6);
  const undoWidth=await apply('폭 실행 취소',()=>button('최근 변경 되돌리기').click());
  assert.deepEqual(undoWidth.entity,longer.entity);
  await measure('undo-width',undoWidth.entity,8,3);
  const undoLength=await apply('길이 실행 취소',()=>button('최근 변경 되돌리기').click());
  assert.deepEqual(undoLength.entity,rotated.entity);
  await page.reload();
  await version(revision);
  assert.deepEqual((await current()).entity,rotated.entity);
  await measure('undo-reloaded',rotated.entity,5,3);
  await openEditor();
  await page.getByLabel('속성 키').selectOption('unit_price');
  await page.getByLabel('속성 값').fill('9500');
  const edited = await apply('속성 수정', () => button('속성 저장').click());
  assert.equal(edited.entity.properties.find(v => v.key==='unit_price').value, 9500);
  await openEditor();
  await page.getByLabel('변경 이유').fill('검토 중 고정');
  assert.equal((await apply('잠금', () => button('잠금').click())).entity.locked, true);
  await openEditor();
  assert.ok(await button('회전 적용').isDisabled());
  await page.getByLabel('변경 이유').fill('검토 종료');
  assert.equal((await apply('잠금 해제', () => button('잠금 해제').click())).entity.locked, false);
  await openEditor();
  await page.getByLabel('변경 이유').fill('배치 재검토');
  await button('객체 삭제').click();
  assert.equal((await apply('삭제', () => button('삭제 확정').click())).entity, undefined);
  await page.reload();
  await version(revision);
  const restored = await apply('삭제 실행 취소', () => button('최근 변경 되돌리기').click());
  assert.deepEqual(restored.entity, edited.entity);
  await page.reload();
  await version(revision);
  assert.deepEqual((await current()).state, restored.state);
  await page.locator('button[data-entity-id="'+entityId+'"]').click();
  await page.waitForFunction(id => document.querySelector('[data-testid=model]')?.dataset.selected===id,entityId);
  await page.screenshot({path:evidence+'/editing-studio.png'});
  await page.goto('/');
  await page.getByLabel('이름 검색').fill('Demo Apartment A');
  await page.locator('[data-project-id=project_demo]').click();
  await page.getByRole('link', { name: '스튜디오 열기', exact: true }).click();
  await version(demoBefore.branch_version);
  assert.equal(await page.locator('button[data-entity-id="'+entityId+'"]').count(), 0);
  await page.goto('/');
  await page.getByLabel('이름 검색').fill(name);
  await page.locator('[data-project-id="'+project+'"]').click();
  await page.getByRole('link', { name: '스튜디오 열기', exact: true }).click();
  await version(revision);
  assert.deepEqual((await current()).entity, edited.entity);
  assert.deepEqual(await read('project_demo/branches/branch_main'), demoBefore);
  const result = {browser:browser.version(),project,entityId,steps,dimensions,operations:await audit.verify(),demoBefore};
  writeFileSync(evidence+'/editing-result.json', JSON.stringify(result,null,2));
  console.log(result);
} catch (error) {
  await page.screenshot({path:evidence+'/editing-failure.png'}).catch(()=>{});
  console.error('UI:', (await page.locator('body').innerText()).slice(-1200));
  throw error;
} finally {
  await browser.close();
}
