import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';

const { chromium } = createRequire(process.env.JIMU_PLAYWRIGHT)('playwright');
const base = process.env.JIMU_REPAIR_WEB;
const root = process.env.JIMU_REPAIR_WORK;
const state = join(root, 'independent-db');
const out = join(root, 'run');
const locks = JSON.parse(await readFile(join(state, 'locks.json')));
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM });
const network = [];
const captures = [];
const storage = {};
const key = (ref) => JSON.stringify([ref.asset_id, ref.version, ref.content_hash]);
const button = (where, name) => where.getByRole('button', { name, exact: true });
const metric = { metric: 'precision', operator: 'gte', enabled: true, threshold: .8 };
const assertOrder = (log, ...names) => {
  const selected = log.filter(({ name }) => names.includes(name));
  assert.deepEqual(selected.map(({ name }) => name), names);
};

async function api(path, body, status = 200) {
  const response = await fetch(base + '/api/v1/' + path, {
    method: body ? 'POST' : 'GET', headers: { 'Content-Type': 'application/json' },
    body: body ? JSON.stringify(body) : undefined,
  });
  const value = await response.json();
  network.push({ kind: 'direct', path, status: response.status, request: body, response: value });
  assert.equal(response.status, status, JSON.stringify(value));
  return value;
}

function readStorage(scenario, checkpoint) {
  const read = JSON.parse(execFileSync(process.env.JIMU_PYTHON, [
    fileURLToPath(new URL('./sqlite_state.py', import.meta.url)),
    join(state, 'assets.sqlite'), scenario,
  ], { encoding: 'utf8' }));
  (storage[scenario] ??= {})[checkpoint] = read;
  return read;
}

function captureBrowserRequests(page, size) {
  const pending = [];
  page.on('response', (response) => {
    const path = new URL(response.url()).pathname;
    if (!path.startsWith('/api/v1/scenes')) return;
    pending.push((async () => {
      network.push({ kind: 'browser', size, path, status: response.status(),
        method: response.request().method(), request: response.request().postDataJSON(),
        response: await response.json() });
    })());
  });
  return pending;
}

async function capture(page, size, label) {
  const dom = await page.locator('main').evaluate((main) => ({
    width: main.clientWidth, scrollWidth: main.scrollWidth, text: main.innerText,
    step: main.querySelector('[aria-current="step"]')?.textContent,
    picks: Array.from(main.querySelectorAll('fieldset select'), (select) => select.value),
    lockDisabled: Array.from(main.querySelectorAll('button')).find((btn) =>
      btn.textContent.trim() === '前往锁定发布快照')?.disabled,
  }));
  assert.equal(dom.width, dom.scrollWidth);
  captures.push({ size, label, browser: browser.version(), ...dom });
  await mkdir(join(out, size), { recursive: true });
  await page.screenshot({ path: join(out, size, label + '.png'), animations: 'disabled' });
}

async function observePost(page, path, action) {
  const response = page.waitForResponse((row) =>
    new URL(row.url()).pathname === '/api/v1/' + path && row.request().method() === 'POST');
  await action();
  return (await response).json();
}

function holdAfterOrigin(page, path, size, name, order) {
  let finish;
  let proceed;
  const origin = new Promise((resolve) => { finish = resolve; });
  const barrier = new Promise((resolve) => { proceed = resolve; });
  let delivered;
  const delivery = new Promise((resolve) => { delivered = resolve; });
  const install = page.route('**/api/v1/' + path, async (route) => {
    const response = await route.fetch();
    const value = await response.json();
    network.push({ kind: 'held-origin', path, size, name, status: response.status(),
      request: route.request().postDataJSON(), response: value });
    assert.equal(response.status(), 200);
    finish(value);
    await barrier;
    order.push({ name, type: 'released' });
    await route.fulfill({ response, json: value });
    delivered();
  }, { times: 1 });
  return { install, origin, async deliver() {
    proceed();
    await delivery;
    await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
  } };
}

async function add(page, ref) {
  await button(page, '添加已发布算法').click();
  const picker = page.getByRole('dialog', { name: '添加已发布算法' });
  await picker.getByRole('searchbox').fill(ref.asset_id);
  const maskRule = ref.asset_id === locks.mask.target_ref.asset_id;
  const version = (newer) => picker.getByRole('checkbox', {
    name: newer ? /Review Version 2/ : /^(?!.*Review Version 2)/,
  });
  await (maskRule ? version(ref.version === '2') : picker.getByRole('checkbox')).check();
  if (maskRule) assert(await version(ref.version !== '2').isDisabled());
  await button(picker, '确认添加').click();
}

const rule = (ref) => ({ rule_ref: ref });
const pin = (selection, report) => ({ ...rule(selection.target_ref), report_ref: report.ref });
const mask = locks.mask.target_ref;
const parking = locks.parking.target_ref;
const maskV2 = locks['version-2-passes'].target_ref;
const activateTemplate = (page, ref = locks.mask_release) =>
  page.getByLabel('策略与提示词来源').selectOption(key(ref));
const selectReport = async (page, ref, report) => {
  const select = page.getByLabel(ref.asset_id + '@' + ref.version);
  if (report) await select.locator(`option[value=${JSON.stringify(key(report.ref))}]`).waitFor({ state: 'attached' });
  await select.selectOption(report ? key(report.ref) : '');
};
const picked = (page, ref) => page.getByLabel(ref.asset_id + '@' + ref.version).inputValue();
const gateButton = (page) => button(page, '重新核证');
const checkButton = (page) => button(page, '执行双门禁校验');
const lockButton = (page) => button(page, '前往锁定发布快照');
const stepOne = (page) => button(page, '1. 选入规则与版本');
const stepTwo = (page) => button(page, '2. 清单摘要');

async function openDraft(page, scenario, navigate = true) {
  if (navigate) await page.goto(base + '/scenes');
  await page.getByRole('searchbox', { name: '搜索场景' }).fill(scenario);
  await button(page, '进入草稿').click();
  await button(page, '添加已发布算法').waitFor();
}

function assertBlocked(gate) {
  assert.equal(gate.ready, false);
  assert(gate.evaluation_issues.some((issue) =>
    issue.code === 'report_required' && key(issue.rule_ref) === key(parking)));
}

function assertComposition(stored, expected) {
  assert.equal(stored.version, expected.ref.version);
  assert.equal(stored.digest, expected.ref.content_hash);
  assert.deepEqual(stored.manifest.categories, expected.categories);
  assert.deepEqual(stored.manifest.active_category_ids, expected.active);
  assert.deepEqual(stored.snapshot.release, stored.manifest);
  assert.deepEqual(stored.report_lock.selections, expected.reports);
}

try {
  const maskGood = await api('evaluation-reports', { selection: locks.mask, metrics: [metric] }, 201);
  const maskGoodV2 = await api('evaluation-reports', { selection: locks['version-2-passes'], metrics: [metric] }, 201);
  let parkGood;
  for (const [width, height] of [[1280, 800], [1440, 900], [1920, 1080]]) {
    const size = `${width}x${height}`;
    const scenario = 'race-fixed-' + width;
    const alternate = 'race-neighbor-' + width;
    const order = [];
    const page = await browser.newPage({ viewport: { width, height } });
    const pending = captureBrowserRequests(page, size);
    const publications = [];
    page.on('request', (request) => {
      if (new URL(request.url()).pathname === '/api/v1/scenes/publish') publications.push(request.postDataJSON());
    });
    const errors = [];
    page.on('pageerror', (error) => errors.push(String(error)));
    await api('scenes/drafts', { scenario_id: scenario, device_id: 'operator-' + width }, 201);
    await api('scenes/drafts', { scenario_id: alternate, device_id: 'other-' + width }, 201);
    const beforeFirstGate = readStorage(scenario, 'before-any-candidate');
    await openDraft(page, scenario);
    await activateTemplate(page);
    await add(page, mask);
    const oldCandidate = holdAfterOrigin(page, 'scenes/candidate', size, 'candidate A', order);
    await oldCandidate.install;
    await button(page, '查看清单').click();
    const one = (await oldCandidate.origin).snapshot.release;
    await add(page, parking);
    await page.getByText('2 个已选类别 · 2 个启用', { exact: false }).waitFor();
    await capture(page, size, '01-selection-edited');
    const newer = await observePost(page, 'scenes/candidate', () => button(page, '查看清单').click());
    const two = newer.snapshot.release;
    assert.equal(one.scenario_id, two.scenario_id);
    assert.equal(one.version, two.version);
    assert.equal(one.categories.length, 1);
    assert.equal(two.categories.length, 2);
    assert.notEqual(one.content_hash, two.content_hash);
    order.push({ name: 'candidate B', type: 'received' });
    await oldCandidate.deliver();
    await page.getByRole('heading', { name: '清单摘要', exact: true }).waitFor();
    const checklist = page.getByRole('region', { name: '快照资产清单' });
    assert.equal(await checklist.getByRole('button', { name: '核对版本引用 ' + parking.asset_id }).count(), 1);
    await capture(page, size, '02-newer-candidate-retained');
    const templates = await api('scenes');
    const parkTemplate = templates.find(({ release }) => release.categories.some(({ rule_ref }) => key(rule_ref) === key(parking)));
    await stepOne(page).click();
    await activateTemplate(page, parkTemplate.ref);
    const oldTemplate = holdAfterOrigin(page, 'scenes/candidate', size, 'old template', order);
    await oldTemplate.install;
    await button(page, '查看清单').click();
    const usingParking = (await oldTemplate.origin).snapshot.release;
    await activateTemplate(page);
    const usingMask = (await observePost(page, 'scenes/candidate', () =>
      button(page, '查看清单').click())).snapshot.release;
    assert.notDeepEqual(usingParking.ranking_policy_ref, usingMask.ranking_policy_ref);
    await oldTemplate.deliver();
    assert.equal(await checklist.getByRole('button', { name: '核对版本引用 ' + usingMask.ranking_policy_ref.asset_id }).count(), 1);
    const [question] = await page.getByRole('checkbox', { name: '随包纳入' }).all();
    await question.uncheck();
    const oldQuestion = holdAfterOrigin(page, 'scenes/gate', size, 'omitted question', order);
    await oldQuestion.install;
    await checkButton(page).click();
    const incomplete = await oldQuestion.origin;
    assert(incomplete.structural.issues.length > 0);
    await stepTwo(page).click();
    await page.getByRole('checkbox', { name: '随包纳入' }).first().check();
    const complete = await observePost(page, 'scenes/gate', () => checkButton(page).click());
    assert.equal(complete.structural.issues.length, 0);
    await oldQuestion.deliver();
    await selectReport(page, mask, maskGood);
    const absent = await observePost(page, 'scenes/gate', () => gateButton(page).click());
    assertBlocked(absent);
    await page.getByText('请选择此规则的唯一报告', { exact: true }).first().waitFor();
    assert.equal(await lockButton(page).isDisabled(), true);
    assert.equal(publications.length, 0);
    assert.deepEqual(readStorage(scenario, 'first-missing-second-report'), beforeFirstGate);
    await capture(page, size, '03-missing-second-report-no-write');
    parkGood ??= await api('evaluation-reports', { selection: locks.parking, metrics: [metric] }, 201);
    if (width === 1280) await observePost(page, 'scenes/gate', () => gateButton(page).click());
    await selectReport(page, parking, parkGood);

    const freshStorage = readStorage(scenario, 'before-gate-race');
    const oldReports = holdAfterOrigin(page, 'scenes/gate', size, 'old report selection', order);
    await oldReports.install;
    await gateButton(page).click();
    assert.equal((await oldReports.origin).ready, true);
    await selectReport(page, parking, null);
    assertBlocked(await observePost(page, 'scenes/gate', () => gateButton(page).click()));
    await oldReports.deliver();
    await page.getByText('请选择此规则的唯一报告', { exact: true }).first().waitFor();
    assert.equal(await lockButton(page).isDisabled(), true);
    assert.equal(await picked(page, parking), '');
    assert.equal(publications.length, 0);
    assert.deepEqual(readStorage(scenario, 'after-report-only-edit'), freshStorage);
    await selectReport(page, parking, parkGood);

    const oldGate = holdAfterOrigin(page, 'scenes/gate', size, 'gate A', order);
    await oldGate.install;
    await gateButton(page).click();
    assert.equal((await oldGate.origin).ready, true);
    await stepOne(page).click();
    await button(page, '移除 ' + locks.mask_categories[0].category_id).click();
    await add(page, maskV2);
    const parkingCategory = two.categories.find(({ rule_ref }) => key(rule_ref) === key(parking)).category_id;
    await page.getByRole('checkbox', { name: '启用 ' + parkingCategory }).uncheck();
    await button(page, '查看清单').click();
    await observePost(page, 'scenes/gate', () => checkButton(page).click());
    await selectReport(page, maskV2, maskGoodV2);
    await selectReport(page, parking, null);
    const secondMissing = await observePost(page, 'scenes/gate', () => gateButton(page).click());
    assertBlocked(secondMissing);
    order.push({ name: 'gate B', type: 'received' });
    await oldGate.deliver();
    await page.getByRole('heading', { name: '双门禁校验', exact: true }).waitFor();
    await page.getByText('请选择此规则的唯一报告', { exact: true }).first().waitFor();
    assert.equal(await lockButton(page).isDisabled(), true);
    assert.equal(await picked(page, maskV2), key(maskGoodV2.ref));
    assert.equal(await picked(page, parking), '');
    assert.equal(publications.length, 0);
    assert.deepEqual(readStorage(scenario, 'after-old-gate'), freshStorage);
    await capture(page, size, '04-old-ready-gate-discarded');
    assertOrder(order, 'candidate B', 'candidate A', 'gate B', 'gate A');

    await selectReport(page, parking, parkGood);
    const acrossDraft = holdAfterOrigin(page, 'scenes/gate', size, 'gate before draft switch', order);
    await acrossDraft.install;
    await gateButton(page).click();
    assert.equal((await acrossDraft.origin).ready, true);
    await button(page, '场景列表').click();
    await openDraft(page, alternate, false);
    await acrossDraft.deliver();
    await page.getByText(alternate + '@1', { exact: true }).waitFor();
    await page.getByText('当前场景尚未配置巡检算法。').waitFor();
    assert.equal(await button(page, '4. 锁定快照').isDisabled(), true);
    await button(page, '场景列表').click();
    await openDraft(page, scenario, false);
    await page.getByText('2 个已选类别 · 1 个启用', { exact: false }).waitFor();
    await button(page, '查看清单').click();
    const allowed = await observePost(page, 'scenes/gate', () => checkButton(page).click());
    assert.equal(allowed.ready, true);
    assert.equal(await picked(page, maskV2), key(maskGoodV2.ref));
    assert.equal(await picked(page, parking), key(parkGood.ref));
    await lockButton(page).click();
    await capture(page, size, '05-current-composition-lock-ready');
    const current = allowed.structural.snapshot.release;
    const categories = [
      { category_id: locks.mask_categories[0].category_id, rule_ref: maskV2 },
      { category_id: parkingCategory, rule_ref: parking },
    ].sort((a, b) => a.category_id.localeCompare(b.category_id));
    const reportPins = categories.map(({ rule_ref }) => key(rule_ref) === key(maskV2)
      ? pin(locks['version-2-passes'], maskGoodV2) : pin(locks.parking, parkGood));
    const active = [locks.mask_categories[0].category_id];
    assert.deepEqual(current.categories, categories);
    assert.deepEqual(current.active_category_ids, active);
    assert.deepEqual(allowed.evaluation_reports, reportPins);
    assert.deepEqual(readStorage(scenario, 'before-sign'), freshStorage);
    const publish = button(page, '确认锁定发布');
    const receipt = await observePost(page, 'scenes/publish', () => publish.evaluate((element) => {
      element.click();
      element.click();
    }));
    await button(page, '提交编译出包').waitFor();
    assert.equal(publications.length, 1);
    const readback = await api('scenes/read', { ref: receipt.ref });
    assert.deepEqual(readback, receipt);
    assert.deepEqual(readback.snapshot.release.categories, categories);
    assert.deepEqual(readback.snapshot.release.active_category_ids, active);
    assert.deepEqual(readback.evaluation_lock.selections, reportPins);
    assert.deepEqual(publications[0].evaluation_reports, reportPins);
    const after = readStorage(scenario, 'after-one-sign');
    assert.equal(after.counts.releases, freshStorage.counts.releases + 1);
    assert.equal(after.counts.release_evaluation_locks, freshStorage.counts.release_evaluation_locks + 1);
    assert.deepEqual(after.management, [['1', 'operator-' + width, receipt.ref.content_hash]]);
    assert.equal(after.releases.length, 1);
    assertComposition(after.releases[0], { ref: receipt.ref, categories, active, reports: reportPins });
    storage[scenario].deliveryOrder = order;
    await capture(page, size, '06-signed-exact-readback');
    assert.deepEqual(errors, []);
    await Promise.all(pending);
    await page.close();
  }
  console.log('Three viewports proved reverse candidate and gate delivery, two selected rules, and one exact publish each.');
} finally {
  await writeFile(join(out, 'dom.json'), JSON.stringify(captures, null, 2) + '\n');
  await writeFile(join(out, 'http.json.gz'), gzipSync(JSON.stringify(network, null, 2)));
  await writeFile(join(out, 'sqlite.json'), JSON.stringify(storage, null, 2) + '\n');
  await browser.close();
}
