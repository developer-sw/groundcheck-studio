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
try {
  const demoBefore = await read('project_demo/branches/branch_main');
  await page.goto('/');
  await page.locator('[data-project-id=project_demo]').waitFor();
  await page.getByLabel('프로젝트 이름').fill(name);
  await button('프로젝트 만들기').click();
  await page.waitForURL(url => url.searchParams.has('project'));
  project = new URL(page.url()).searchParams.get('project');
  assert.notEqual(project, 'project_demo');
  revision = 1;
  await version(revision);
  assert.equal((await current()).state.entities.length, 0);
  assert.equal((await read(project + '/membership')).role, 'owner');

  await button('프로젝트 설정').click();
  await page.getByLabel('프로젝트 이름').fill(name + ' 수정');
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
  await page.locator('[data-project-id=project_demo]').click();
  await version(demoBefore.branch_version);
  assert.equal(await page.locator('button[data-entity-id="'+entityId+'"]').count(), 0);
  await page.goto('/');
  await page.locator('[data-project-id="'+project+'"]').click();
  await version(revision);
  assert.deepEqual((await current()).entity, edited.entity);
  assert.deepEqual(await read('project_demo/branches/branch_main'), demoBefore);
  const result = {browser:browser.version(),project,entityId,steps,operations:await audit.verify(),demoBefore};
  writeFileSync(evidence+'/editing-result.json', JSON.stringify(result,null,2));
  console.log(result);
} catch (error) {
  await page.screenshot({path:evidence+'/editing-failure.png'}).catch(()=>{});
  console.error('UI:', (await page.locator('body').innerText()).slice(-1200));
  throw error;
} finally {
  await browser.close();
}
