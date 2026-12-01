import assert from 'node:assert/strict';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const require = createRequire(process.env.JIMU_PLAYWRIGHT);
const { chromium } = require('playwright');
const output = process.env.JIMU_STAGE_C_OUTPUT;
const product = process.env.JIMU_STAGE_C_WEB ?? 'http://127.0.0.1:24062';
const prototype = process.env.JIMU_STAGE_C_PROTOTYPE ?? 'http://127.0.0.1:24063/jimu_v3_2_workbench.html';
const empty = process.env.JIMU_STAGE_C_EMPTY ?? 'http://127.0.0.1:24064';
const state = process.env.JIMU_STAGE_C_STATE;
const locks = JSON.parse(await readFile(join(state, 'locks.json')));
const tailwind = await readFile(process.env.JIMU_TAILWIND);
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM, headless: true });
const summary = { started: new Date().toISOString(), browser: browser.version(), viewports: {} };
const reportPath = '/api/v1/evaluation-reports';
const writeJson = (name, value) => writeFile(join(output, name), JSON.stringify(value, null, 2) + '\n');
const button = (page, name) => page.getByRole('button', { name, exact: true });
const link = (page, name) => page.getByRole('link', { name, exact: true });
const heading = (page, name) => page.getByRole('heading', { name, exact: true });
const menu = (page) => page.getByRole('navigation', { name: '评测中心页面' });
const views = (page) => page.getByRole('navigation', { name: '结果视图' });
const metric = (name, operator, threshold, enabled = true) => ({ metric: name, operator, threshold, enabled });
const queryRef = (ref, prefix = '') => ({
  [prefix + 'id']: ref.asset_id, [prefix + 'version']: ref.version, [prefix + 'hash']: ref.content_hash,
});
function reportUrl(ref) {
  const query = new URLSearchParams({ version: ref.version, content_hash: ref.content_hash });
  return `${reportPath}/${ref.asset_id}?${query}`;
}
function launchUrl(selection) {
  const query = new URLSearchParams({ ...queryRef(selection.target_ref),
    ...queryRef(selection.dataset_ref, 'dataset_'), kind: selection.kind,
    ...(selection.field_key ? { field: selection.field_key } : {}) });
  return `/evaluations/launch?${query}`;
}
function requestLog(page, records) {
  page.on('response', (response) => {
    const address = new URL(response.url());
    if (!address.pathname.startsWith('/api/')) return;
    records.push({ path: address.pathname, query: address.search, method: response.request().method(),
      status: response.status(), request: response.request().postDataJSON() ?? undefined });
  });
}
async function screenshot(page, path) {
  await page.screenshot({ path, animations: 'disabled' });
}
async function capture(page, dir, name, stats) {
  const result = await page.evaluate(() => {
    const main = document.querySelector('main');
    const pane = document.querySelector('.evaluation-results');
    const region = (selector) => {
      const element = document.querySelector(selector);
      if (!element) return null;
      const { x, y, width, height } = element.getBoundingClientRect();
      return { x, y, width, height, scrollWidth: element.scrollWidth };
    };
    return { screen: [innerWidth, innerHeight], documentWidth: document.documentElement.scrollWidth,
      main: [main.clientWidth, main.scrollWidth], breadcrumbs: document.querySelector('.crumbbar')?.innerText,
      h1: document.querySelector('h1')?.innerText, focused: document.activeElement?.getAttribute('aria-label')
        ?? document.activeElement?.innerText?.trim().slice(0, 65),
      list: region('.evaluation-results'), switcher: region('.evaluation-switch'), detail: region('.validation-columns > div'),
      listOverflowY: pane && getComputedStyle(pane).overflowY,
      table: region('.validation-table'), form: region('.validation-form'),
      forbiddenControls: [...document.querySelectorAll('button')].filter((item) => /原型测试视角切换|重置演示/.test(item.innerText)).length,
      dom: main.innerText.slice(0, 7000) };
  });
  assert.equal(result.documentWidth, result.screen[0], name);
  assert.equal(result.main[0], result.main[1], name);
  assert.equal(result.forbiddenControls, 0);
  if (result.switcher) {
    assert.equal(result.listOverflowY, 'auto');
    assert.ok(result.switcher.x >= result.list.x && result.switcher.x + result.switcher.width <= result.list.x + result.list.width);
    if (result.screen[0] >= 1280) assert.ok(result.detail.x > result.list.x + result.list.width);
  }
  stats[name] = result;
  await screenshot(page, join(dir, name + '.png'));
}
async function api(context, log, method, path, input, expected = 200) {
  const response = await context.request.fetch(product + path, { method, ...(input === undefined ? {} : { data: input }) });
  const body = await response.json();
  log.push({ method, path, request: input, status: response.status(), response: body });
  assert.equal(response.status(), expected, JSON.stringify({ path, body }));
  return body;
}

await mkdir(output, { recursive: true });
try {
  for (const [width, height] of [[1280, 800], [1440, 900], [1920, 1080]]) {
    const name = `${width}x${height}`;
    const dir = join(output, name);
    await mkdir(dir, { recursive: true });
    const evidence = summary.viewports[name] = { browserCalls: [], dom: {}, errors: [] };
    const context = await browser.newContext({ viewport: { width, height } });
    const page = await context.newPage();
    const reference = await context.newPage();
    page.setDefaultTimeout(10000);
    reference.setDefaultTimeout(10000);
    requestLog(page, evidence.browserCalls);
    page.on('pageerror', (error) => evidence.errors.push(error.message));
    try {
      await reference.route('https://cdn.tailwindcss.com/3.4.17', (route) =>
        route.fulfill({ body: tailwind, contentType: 'application/javascript' }));
      await reference.goto(prototype);
      await reference.locator('[data-nav="eval"]').click();
      await reference.locator('[data-action="eval-view"][data-v="rule"]').waitFor();
      await screenshot(reference, join(dir, 'prototype-rule.png'));
      await reference.locator('[data-action="eval-view"][data-v="block"]').click();
      await reference.locator('[data-action="eval-block-tab"]').first().waitFor();
      await screenshot(reference, join(dir, 'prototype-block.png'));
      await reference.locator('[data-action="eval-page"][data-page="launch"]').click();
      await screenshot(reference, join(dir, 'prototype-launch.png'));
      await reference.locator('[data-action="eval-page"][data-page="datasets"]').first().click();
      await screenshot(reference, join(dir, 'prototype-datasets.png'));

      await page.goto(product + '/evaluations');
      const search = page.getByRole('searchbox', { name: '搜索评测报告' });
      await search.fill('找不到的样本');
      await page.getByText('没有符合条件的评测报告。', { exact: true }).waitFor();
      await search.fill(locks.parking.dataset_ref.asset_id);
      const list = page.getByRole('region', { name: '评测报告列表' });
      await list.locator('.evaluation-result-row').filter({ hasText: '已登记证据' }).click();
      await heading(page, '真值与观测分布').waitFor();
      await page.getByText('false-positive-sample', { exact: true }).waitFor();
      await capture(page, dir, '01-rule', evidence.dom);
      const exactChip = button(page, '核对版本引用 ' + locks.parking.dataset_ref.asset_id);
      await exactChip.focus();
      await exactChip.press('Enter');
      await page.getByRole('dialog', { name: '精确版本引用' }).waitFor();
      await page.keyboard.press('Escape');
      await page.getByRole('dialog').waitFor({ state: 'hidden' });
      assert.ok(await exactChip.evaluate((item) => document.activeElement === item));
      const ruleUrl = page.url();
      await link(page, '查看数据集来源').click();
      await heading(page, '停车零值样本 · 样本来源').waitFor();
      assert.equal(new URL(page.url()).searchParams.get('dataset_hash'), locks.parking.dataset_ref.content_hash);
      await page.getByRole('cell', { name: 'rule-labels.json', exact: true }).waitFor();
      await button(page, '返回评测中心').click();
      await page.waitForURL(ruleUrl);
      assert.equal(await search.inputValue(), locks.parking.dataset_ref.asset_id);

      await link(views(page), '积木结果').click();
      await page.getByText('question-unknown-sample', { exact: true }).waitFor();
      await capture(page, dir, '02-block', evidence.dom);
      for (const [label, node] of [['主体 N03', 'N03'], ['工具 N05', 'N05']]) {
        await link(page, label).click();
        await page.getByText(new RegExp(node + ' 评测结果协议尚未接入')).waitFor();
        if (width === 1440) await capture(page, dir, node + '-unsupported', evidence.dom);
      }
      await link(menu(page), '测试数据管理').click();
      await heading(page, '测试数据集清单').waitFor();
      const datasetSearch = page.getByRole('searchbox', { name: '搜索测试数据集' });
      await datasetSearch.fill('停车目录版本');
      await page.getByRole('row', { name: /停车目录版本/ }).getByRole('link', { name: '查看来源' }).click();
      await page.getByText('此版本已登记目录，尚无可用于重算的样本证据。').waitFor();
      await capture(page, dir, '04-datasets', evidence.dom);

      await page.goto(product + launchUrl(locks.parking));
      const run = button(page, '重算已登记证据');
      await run.waitFor();
      await page.getByText(/3 个样本 · rule-labels.json/).waitFor();
      const before = evidence.browserCalls.length;
      await run.click();
      await page.getByRole('alert').filter({ hasText: '请至少启用一项适用指标' }).waitFor();
      await button(page, '添加指标').click();
      await page.getByRole('spinbutton', { name: '阈值' }).fill('0');
      await page.getByRole('checkbox', { name: '启用精确率' }).uncheck();
      await run.click();
      await page.getByRole('alert').filter({ hasText: '请至少启用一项适用指标' }).waitFor();
      assert.equal(evidence.browserCalls.slice(before).filter((item) => item.method === 'POST').length, 0);
      await page.getByRole('checkbox', { name: '启用精确率' }).check();
      await page.getByRole('combobox', { name: '运算符' }).selectOption('lte');
      const launchChip = button(page, '核对版本引用 ' + locks.parking.dataset_ref.asset_id);
      await launchChip.click();
      const referenceDialog = page.getByRole('dialog', { name: '精确版本引用' });
      await button(referenceDialog, '复制引用').click();
      await button(referenceDialog, '关闭').click();
      await referenceDialog.waitFor({ state: 'hidden' });
      assert.equal(evidence.browserCalls.slice(before).filter((item) => item.method === 'POST').length, 0);
      await capture(page, dir, '03-launch', evidence.dom);
      const saved = page.waitForResponse((response) => new URL(response.url()).pathname === reportPath
        && response.request().method() === 'POST');
      await run.click();
      const wire = await saved;
      assert.equal(wire.status(), 201);
      evidence.saved = await wire.json();
      assert.deepEqual(evidence.saved.snapshot.metrics, [{ ...metric('precision', 'lte', 0), measured: 0, conclusion: 'passed' }]);
      await heading(page, '本次门禁快照').waitFor();
      await capture(page, dir, '05-immutable-zero', evidence.dom);
      await page.reload();
      await heading(page, '本次门禁快照').waitFor();
      assert.equal(new URL(page.url()).searchParams.get('report_hash'), evidence.saved.ref.content_hash);
      assert.deepEqual(evidence.errors, []);
      assert.equal(evidence.browserCalls.filter((item) => item.method === 'POST').length, 1);
      await writeJson(name + '/browser.json', evidence);
    } finally {
      await context.close();
    }
  }

  const edge = await browser.newContext({ viewport: { width: 390, height: 844 } });
  try {
    const page = await edge.newPage();
    await page.goto(product + '/evaluations');
    const opener = button(page, '主导航');
    await opener.press('Enter');
    await page.getByRole('dialog', { name: '工作台导航' }).waitFor();
    await page.keyboard.press('Escape');
    await page.getByRole('dialog', { name: '工作台导航' }).waitFor({ state: 'hidden' });
    assert.ok(await opener.evaluate((item) => document.activeElement === item));
    await link(menu(page), '发起评测').click();
    await heading(page, '选择评测对象与测试数据集').waitFor();
    await capture(page, output, 'narrow-launch', summary.narrow = {});
    await page.goto(empty + '/evaluations');
    await heading(page, '暂无评测报告').waitFor();
    await screenshot(page, join(output, 'no-registered-evidence.png'));
    await link(menu(page), '测试数据管理').click();
    await page.getByText('暂无已登记的数据集或样本证据。').waitFor();
    await screenshot(page, join(output, 'no-registered-datasets.png'));
  } finally {
    await edge.close();
  }

  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const log = [];
  try {
    const test = (method, path, input, expected) => api(context, log, method, path, input, expected);
    const create = (selection, metrics, status = 201) => test('POST', reportPath, { selection, metrics }, status);
    for (const invalid of [[], [metric('precision', 'gte', 0, false)],
      [metric('precision', 'gte', 0), metric('precision', 'lte', 1)], [metric('iou', 'gte', 0)]]) {
      const result = await create(locks.mask, invalid, 422);
      assert.deepEqual(result.detail[0].loc.slice(0, 2), ['body', 'metrics']);
    }
    await create({ ...locks.parking, dataset_ref: locks.catalog_only }, [metric('precision', 'gte', 0)], 404);
    const older = await create(locks.mask, [metric('precision', 'gte', 0.8),
      metric('unknown_rate', 'lte', 0.4), metric('f1', 'gte', 0.9, false)]);
    const newer = await create(locks.mask, [metric('precision', 'gte', 0.8),
      metric('unknown_rate', 'lte', 0.2), metric('f1', 'gte', 0.9, false)]);
    assert.equal(older.snapshot.gate_status, 'passed');
    assert.equal(newer.snapshot.gate_status, 'failed');
    assert.equal(newer.snapshot.metrics[1].measured, 1 / 3);
    assert.equal(newer.snapshot.metrics[1].conclusion, 'failed');
    assert.equal(older.snapshot.metrics[1].conclusion, 'passed');
    const question = await create(locks.question, [metric('precision', 'gte', 0)]);
    assert.deepEqual(question.snapshot.metrics[0], { ...metric('precision', 'gte', 0), measured: null, conclusion: 'uncomputable' });
    const candidate = await test('POST', '/api/v1/scenes/candidate', {
      scenario_id: 'stage_c_approval', version: '1', name: '阶段 C 精确报告签发',
      base_ref: locks.mask_release, categories: locks.mask_categories, active_category_ids: locks.mask_active,
    });
    const source = { snapshot_json: candidate.snapshot_json };
    const pin = { rule_ref: locks.mask.target_ref, report_ref: older.ref };
    const other = { ...pin, report_ref: newer.ref };
    for (const [evaluation_reports, code] of [
      [undefined, 'report_required'], [[pin, other], 'duplicate_rule_selection'],
      [[{ ...pin, report_ref: question.ref }], 'report_identity_mismatch'], [[other], 'report_gate_failed'],
    ]) {
      const response = await test('POST', '/api/v1/scenes/publish', { ...source, evaluation_reports }, 409);
      assert.equal(response.detail.gate.evaluation_issues[0].code, code);
    }
    const published = await test('POST', '/api/v1/scenes/publish', { ...source, evaluation_reports: [pin] });
    assert.deepEqual(published.evaluation_lock.selections, [pin]);
    const bundle = (await test('POST', '/api/v1/scenes/compile', { ref: published.ref })).bundle;
    const bind = { release_ref: published.ref, bundle_digest: bundle.bundle_hash,
      approval: { expected_bundle_digest: bundle.bundle_hash, policy_lock: bundle.policy_lock }, unknown_policy: 'manual_review' };
    const installed = await test('POST', '/api/v1/operations/bind', bind);
    assert.deepEqual(installed.launch_evaluation.evaluation_reports, [pin]);
    assert.deepEqual(await test('GET', reportUrl(older.ref)), older);
    const page = await context.newPage();
    page.setDefaultTimeout(10000);
    const browserCalls = [];
    requestLog(page, browserCalls);
    await page.goto(product + '/scenes');
    await button(page, '新建巡检场景').click();
    await page.getByLabel('场景名称').fill('阶段 C 浏览器门禁选择');
    await page.getByLabel('场景标识').fill('stage_c_browser');
    const base = page.getByLabel('策略来源快照');
    const maskOption = await base.locator('option').filter({
      hasText: locks.mask_release.asset_id + '@' + locks.mask_release.version,
    }).getAttribute('value');
    await base.selectOption(maskOption);
    await button(page, '进入发布向导').click();
    await button(page, '查看清单').click();
    await button(page, '执行双门禁校验').click();
    await page.getByText('请选择此规则的唯一报告', { exact: true }).waitFor();
    const selector = page.getByRole('combobox', { name: `${pin.rule_ref.asset_id}@${pin.rule_ref.version}` });
    assert.equal(await selector.inputValue(), '');
    const opt = await selector.locator('option').filter({ hasText: pin.report_ref.content_hash.slice(-12) }).getAttribute('value');
    await selector.selectOption(opt);
    await button(page, '重新核证').click();
    await page.getByText('两项门禁通过', { exact: true }).waitFor();
    await capture(page, output, 'gate-explicit-selection', summary.gate = {});
    await button(page, '前往锁定发布快照').click();
    await button(page, '确认锁定发布').click();
    await heading(page, '签发锁定的评测报告').waitFor();
    const publishedRequest = browserCalls.find((entry) => entry.path === '/api/v1/scenes/publish');
    assert.deepEqual(publishedRequest.request.evaluation_reports, [pin]);
    await page.getByRole('link', { name: /查看报告/ }).click();
    await heading(page, '本次门禁快照').waitFor();
    assert.equal(new URL(page.url()).searchParams.get('report_hash'), pin.report_ref.content_hash);
    await button(page, '返回场景与发布').click();
    await heading(page, '签发锁定的评测报告').waitFor();
    await writeJson('browser-scene-http.json', browserCalls);
    await writeJson('before-restart.json', { reports: [older, newer, question], published, bind, installed });
  } finally {
    await writeJson('publication-http.json', log);
    await context.close();
  }
} finally {
  summary.finished = new Date().toISOString();
  await writeJson('browser-summary.json', summary);
  await browser.close();
}
