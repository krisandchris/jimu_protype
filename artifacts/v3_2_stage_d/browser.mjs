import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { gzipSync } from 'node:zlib';

const { chromium } = createRequire(process.env.JIMU_PLAYWRIGHT)('playwright');
const state = process.env.JIMU_STAGE_D_STATE;
const output = process.env.JIMU_STAGE_D_OUTPUT;
const product = process.env.JIMU_STAGE_D_WEB ?? 'http://127.0.0.1:24882';
const prototype = process.env.JIMU_STAGE_D_PROTOTYPE ?? 'http://127.0.0.1:24883/jimu_v3_2_workbench.html';
const activeConfig = join(state, 'active-engineering.json');
const graphConfig = await readFile(join(state, 'engineering.json'), 'utf8');
const legacyConfig = JSON.stringify({ ...JSON.parse(graphConfig), compiler_version: 'M2.2/1', graph_settings: null });
const locks = JSON.parse(await readFile(join(state, 'locks.json')));
const tailwind = await readFile(process.env.JIMU_TAILWIND);
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM, headless: true });
const key = (ref) => JSON.stringify([ref.asset_id, ref.version, ref.content_hash]);
const button = (page, name) => page.getByRole('button', { name, exact: true });
const metric = (threshold) => ({ metric: 'precision', operator: 'gte', enabled: true, threshold });
const network = [];
const summary = { started: new Date().toISOString(), browser: browser.version(), viewports: {}, proofs: {} };
const save = async (name, value) => writeFile(join(output, name), JSON.stringify(value, null, 2) + '\n');
const hash = (bytes) => createHash('sha256').update(bytes).digest('hex');

async function api(path, body, status = 200) {
  const method = body === undefined ? 'GET' : 'POST';
  const reply = await fetch(product + '/api/v1/' + path, {
    method, headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await reply.json();
  network.push({ path, method, request: body, status: reply.status, response: data });
  assert.equal(reply.status, status, JSON.stringify(data));
  return data;
}

async function capture(page, directory, name, panel = '.scene-pipeline') {
  const result = await page.evaluate((selector) => {
    const bounds = (element) => element && {
      x: Math.round(element.getBoundingClientRect().x),
      width: element.clientWidth,
      scroll: element.scrollWidth,
    };
    const area = document.querySelector(selector);
    return {
      viewport: [innerWidth, innerHeight], documentWidth: document.documentElement.scrollWidth,
      main: bounds(document.querySelector('main')), content: bounds(area),
      nodes: [...document.querySelectorAll('.scene-node')].map((row) => ({ id: row.dataset.node, open: row.open })),
      crumbs: document.querySelector('.crumbbar')?.innerText,
      text: (area ?? document.querySelector('main') ?? document.body).innerText,
    };
  }, panel);
  assert.equal(result.documentWidth, result.viewport[0]);
  if (result.main) assert.equal(result.main.width, result.main.scroll);
  if (result.content) assert.equal(result.content.width, result.content.scroll);
  await page.screenshot({ path: join(directory, name + '.png'), animations: 'disabled' });
  return result;
}

async function prototypeViews(context, directory) {
  const page = await context.newPage();
  await page.route('https://cdn.tailwindcss.com/3.4.17', (route) => route.fulfill({
    status: 200, contentType: 'application/javascript', body: tailwind,
  }));
  await page.goto(prototype);
  await page.locator('[data-nav="releases"]:visible').first().click();
  const list = await capture(page, directory, 'reference-list', '[data-input="rel-search"]');
  await page.locator('[data-action="rel-open"]:visible').first().click();
  const detail = await capture(page, directory, 'reference-detail');
  await page.close();
  return { list, detail };
}

async function waitPost(page, path, action, status = 200) {
  const pending = page.waitForResponse((reply) =>
    new URL(reply.url()).pathname === '/api/v1/' + path && reply.request().method() === 'POST');
  await action();
  const reply = await pending;
  const data = await reply.json();
  network.push({ path, method: 'POST', request: reply.request().postDataJSON(), status: reply.status(), response: data });
  assert.equal(reply.status(), status, JSON.stringify(data));
  return data;
}

async function openNode(page, id, text) {
  const node = page.locator(`.scene-node[data-node="${id}"]`);
  await node.locator('summary').first().click();
  await node.getByText(text, { exact: false }).first().waitFor();
  return node;
}

async function databaseHashes() {
  return Object.fromEntries(await Promise.all(
    ['assets.sqlite', 'deployment.sqlite', 'policy.sqlite'].map(async (name) => [
      name, hash(await readFile(join(state, name))),
    ]),
  ));
}

try {
  const maskReport = await api('evaluation-reports', { selection: locks.mask, metrics: [metric(.8)] }, 201);
  const blockedReport = await api('evaluation-reports', { selection: locks.parking, metrics: [metric(.8)] }, 201);
  const catalog = await api('capabilities');
  const ruleFor = (ref) => catalog.find((row) => row.rule_id === ref.asset_id && row.version === ref.version && row.content_hash === ref.content_hash);
  const mask = ruleFor(locks.mask.target_ref);
  const parking = ruleFor(locks.parking.target_ref);
  const maskPin = { rule_ref: locks.mask.target_ref, report_ref: maskReport.ref };
  const parkingPin = { rule_ref: locks.parking.target_ref, report_ref: blockedReport.ref };
  const rejected = [
    { scenario_id: 'invalid', device_id: '  ' },
    { scenario_id: 'invalid', device_id: 'A、B' },
    { scenario_id: 'invalid', device_id: ['A', 'B'] },
    { scenario_id: ' a b ', device_id: 'manual' },
  ];
  for (const bad of rejected) await api('scenes/drafts', bad, 422);

  for (const [width, height] of [[1280, 800], [1440, 900], [1920, 1080]]) {
    const first = width === 1280;
    const size = `${width}x${height}`;
    const scenario_id = `stage-d-${width}`;
    const device_id = `controlled-manual-${width}`;
    const directory = join(output, size);
    await mkdir(directory, { recursive: true });
    const context = await browser.newContext({ viewport: { width, height } });
    const current = summary.viewports[size] = { prototype: await prototypeViews(context, directory), product: {} };
    const page = await context.newPage();
    const consoleErrors = [];
    page.on('pageerror', (error) => consoleErrors.push(error.message));
    await page.goto(product + '/scenes');
    await page.getByText('缺少管理设备关联', { exact: false }).first().waitFor();
    const search = page.getByRole('searchbox', { name: '搜索场景' });
    await search.fill('stage-d-search-miss');
    await page.getByText('没有符合条件的场景。').waitFor();
    await search.fill('');
    current.product.list = await capture(page, directory, '01-list', '.validation-scene-list');
    const create = button(page, '新建巡检场景');
    await create.click();
    const dialog = page.getByRole('dialog', { name: '新建巡检场景' });
    assert.deepEqual(await dialog.locator('input').evaluateAll((rows) => rows.map(({ name, value }) => [name, value])),
      [['scenario_id', ''], ['device_id', '']]);
    await page.keyboard.press('Escape');
    assert.equal(await dialog.isVisible(), false);
    assert.equal(await create.evaluate((element) => document.activeElement === element), true);
    await create.click();
    await dialog.locator('[name="scenario_id"]').fill(' ' + scenario_id + ' ');
    await dialog.locator('[name="device_id"]').fill('one,two');
    await button(dialog, '创建场景').click();
    await dialog.getByRole('alert').waitFor();
    assert.equal((await api('scenes/drafts')).some((row) => row.scenario_id === scenario_id), false);
    await dialog.locator('[name="device_id"]').fill(' ' + device_id + ' ');
    current.product.create = await capture(page, directory, '02-create', 'dialog[open]');
    const draft = await waitPost(page, 'scenes/drafts', () => button(dialog, '创建场景').click(), 201);
    assert.deepEqual(draft, { scenario_id, device_id, version: '1' });
    await page.getByText('当前场景尚未配置巡检算法。').waitFor();
    assert.equal(await page.locator('.scene-node[open]').count(), 0);
    current.product.draft = await capture(page, directory, '03-draft');
    await page.reload();
    await search.fill(device_id);
    await button(page, '进入草稿').click();
    await page.getByLabel('策略与提示词来源').selectOption(key(locks.mask_release));
    const add = button(page, '添加已发布算法');
    await add.click();
    const picker = page.getByRole('dialog', { name: '添加已发布算法' });
    const pickerSearch = picker.getByRole('searchbox');
    await pickerSearch.fill('stage-d-no-such-rule');
    await picker.getByText('没有符合条件的已发布算法。').waitFor();
    await pickerSearch.fill(mask.rule_id);
    await picker.getByRole('checkbox', { name: mask.name + ' · ' + mask.category_id, exact: true }).check();
    await pickerSearch.fill(parking.rule_id);
    await picker.getByRole('checkbox', { name: parking.name + ' · ' + parking.category_id, exact: true }).check();
    current.product.picker = await capture(page, directory, '04-picker', 'dialog[open]');
    await button(picker, '确认添加').click();
    assert.equal(await add.evaluate((element) => document.activeElement === element), true);
    await page.getByRole('checkbox', { name: '启用 ' + parking.category_id }).uncheck();
    const candidate = await waitPost(page, 'scenes/candidate', () => button(page, '查看清单').click());
    if (first) {
      for (const box of await page.getByRole('checkbox', { name: '随包纳入' }).all()) {
        await box.uncheck();
      }
    }
    const denied = await waitPost(page, 'scenes/gate', () => button(page, '执行双门禁校验').click());
    assert.equal(denied.ready, false);
    assert.deepEqual(denied.evaluation_issues.map(({ code }) => code), ['report_required', 'report_required']);
    if (first) assert(denied.structural.issues.length >= 2);
    current.product.denied = await capture(page, directory, '05-denied');
    const source = { snapshot_json: candidate.snapshot_json };
    const absent = await api('scenes/publish', source, 409);
    assert.equal(absent.detail.kind, 'gate_rejected');
    const mismatched = await api('scenes/publish', { ...source, evaluation_reports: [
      { ...maskPin, report_ref: parkingPin.report_ref }, parkingPin,
    ] }, 409);
    assert(mismatched.detail.gate.evaluation_issues.some(({ code }) => code === 'report_identity_mismatch'));
    const under = await api('scenes/publish', { ...source, evaluation_reports: [maskPin, parkingPin] }, 409);
    assert(under.detail.gate.evaluation_issues.some(({ code }) => code === 'report_gate_failed'));
    assert(!(await api('scenes')).some(({ ref }) => ref.asset_id === scenario_id));
    await button(page, '1. 选入规则与版本').click();
    await page.getByRole('button', { name: '移除 ' + parking.category_id }).click();
    assert.equal(await button(page, '4. 锁定快照').isDisabled(), true);
    await button(page, '查看清单').click();
    await button(page, '执行双门禁校验').click();
    const selectReport = page.getByRole('group', { name: '签发使用的精确评测报告' }).getByRole('combobox');
    await selectReport.locator('option').nth(1).waitFor({ state: 'attached' });
    await selectReport.selectOption(key(maskReport.ref));
    const allowed = await waitPost(page, 'scenes/gate', () => button(page, '重新核证').click());
    assert.equal(allowed.ready, true);
    await button(page, '前往锁定发布快照').click();
    const signed = await waitPost(page, 'scenes/publish', () => button(page, '确认锁定发布').click());
    assert.deepEqual(signed.device_association, { release_ref: signed.ref, device_id });
    assert.deepEqual((await api('scenes/read', { ref: signed.ref })).ref, signed.ref);
    await button(page, '提交编译出包').waitFor();
    current.product.signed = await capture(page, directory, '06-signed');
    const compile = () => button(page, '提交编译出包').click();
    if (first) {
      const missing = await waitPost(page, 'scenes/compile', compile, 503);
      assert.equal(missing.detail, 'scene_engineering_unavailable');
      await page.getByRole('alert').filter({ hasText: 'JIMU_SCENE_ENGINEERING' }).waitFor();
      current.product.missingEngineering = await capture(page, directory, '07-missing-engineering');
    }
    await writeFile(activeConfig, legacyConfig);
    const { bundle: legacy } = await waitPost(page, 'scenes/compile', compile);
    await page.getByRole('heading', { name: 'CompiledBundle · M2.2/1' }).waitFor();
    assert.equal(await page.locator('.scene-node[open]').count(), 0);
    await openNode(page, 'n02', 'N02 图路由不可用');
    await openNode(page, 'n03', 'N03 Profile 不可用');
    current.product.legacy = await capture(page, directory, '08-legacy');

    await writeFile(activeConfig, graphConfig);
    const { bundle: graph } = await waitPost(page, 'scenes/compile', compile);
    assert.notEqual(graph.bundle_hash, legacy.bundle_hash);
    const selectBundle = page.getByLabel('编译 Bundle');
    await selectBundle.waitFor();
    assert.equal(await selectBundle.inputValue(), '');
    assert.equal(await page.getByRole('heading', { name: 'CompiledBundle · M2.2/1' }).count(), 0);
    current.product.multiple = await capture(page, directory, '09-multiple');
    await waitPost(page, 'scenes/compiled-preview', () => selectBundle.selectOption(graph.bundle_hash));
    await page.getByRole('heading', { name: 'CompiledBundle · M3.1/2' }).waitFor();
    assert.equal(await page.locator('.scene-node[open]').count(), 0);
    current.product.graph = await capture(page, directory, '10-graph-closed');
    for (const [node, text] of [
      ['n01', '策略拒绝降级'], ['n02', '零规则命中'], ['n03', '定位 Profile 版本'],
      ['n04', '一条 user 消息'], ['n05', '空计划'], ['n06', '旧 WP-A2 JEV 协议'],
    ]) {
      await openNode(page, node, text);
      current.product[node] = await capture(page, directory, '11-' + node);
      await page.locator(`[data-node="${node}"] > summary`).click();
    }
    assert.equal((await api('scenes/compiled-preview', {
      release_ref: signed.ref, bundle_digest: legacy.bundle_hash,
    })).bundle.compiler_version, 'M2.2/1');
    await api('scenes/compiled-preview', { release_ref: locks.mask_release, bundle_digest: graph.bundle_hash }, 404);
    if (first) {
      const install = {
        release_ref: signed.ref, bundle_digest: graph.bundle_hash, unknown_policy: 'manual_review',
        approval: { expected_bundle_digest: graph.bundle_hash, policy_lock: graph.policy_lock },
      };
      const receipt = await api('operations/bind', install);
      assert.equal(receipt.trace.build.bundle_digest, graph.bundle_hash);
      assert(receipt.trace.binding.outcome.deployment_digest);
      const before = await databaseHashes();
      const changed = JSON.parse(graphConfig);
      changed.graph_settings.execution_config.timeout_ms += 1;
      await writeFile(activeConfig, JSON.stringify(changed));
      const conflict = await api('operations/bind', install, 409);
      assert.equal(conflict.detail, 'engineering_changed_recompile_selected_release');
      const after = await databaseHashes();
      assert.deepEqual(after, before);
      summary.proofs.engineeringConflict = { before, after, conflict };
      await writeFile(activeConfig, graphConfig);
      await page.reload();
      await waitPost(page, 'scenes/compiled-preview', () => page.getByLabel('编译 Bundle').selectOption(graph.bundle_hash));
      await page.getByText('宿主已绑定', { exact: false }).waitFor();
      current.product.installed = await capture(page, directory, '12-bound');
    }
    assert.deepEqual(consoleErrors, []);
    current.release = signed.ref;
    current.bundles = [legacy.bundle_hash, graph.bundle_hash];
    await context.close();
  }
  summary.finished = new Date().toISOString();
} finally {
  await save('dom.json', summary);
  await writeFile(join(output, 'http.json.gz'), gzipSync(JSON.stringify(network, null, 2) + '\n'));
  await browser.close();
}
