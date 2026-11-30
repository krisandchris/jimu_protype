import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { createServer } from 'node:net';
import { mkdir, mkdtemp, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { sceneConflictRegression, sceneNavigationRegression } from './scene-regressions.mjs';
import { scenePublishRecovery } from './scene-publish-recovery.mjs';

const here = fileURLToPath(new URL('.', import.meta.url));
const root = resolve(here, '../..');
const frontend = join(root, 'frontend');
const out = resolve(process.env.FE3_OUT || join(here, 'r3', 'browser'));
const require = createRequire(join(frontend, 'package.json'));
const playwright = process.env.FE3_PLAYWRIGHT || execFileSync('which', ['playwright'], { encoding: 'utf8' }).trim();
const { chromium } = createRequire(playwright)('playwright');
const { createServer: vite } = await import(pathToFileURL(require.resolve('vite')));
const tailwind = require('tailwindcss');
const autoprefixer = require('autoprefixer');
const python = process.env.JIMU_PYTHON || join(root, '.venv/bin/python');
const git = (...args) => execFileSync('git', args, { cwd: root, encoding: 'utf8' }).trim();
const sizes = [{ width: 1440, height: 900 }, { width: 1280, height: 800 }];
const screens = ['01_algorithm', '02_blocks', '03_scenes', '04_blocked', '05_published', '06_bundle'];
const prototype = 'docs/ui/jimu_v3_1_workbench.html';
const evidence = {
  source: process.env.FE3_PRODUCT || git('rev-parse', '006bf40'),
  prototype: git('rev-parse', `HEAD:${prototype}`), normal: {}, failures: {}, reference: {},
  historicalEvidence: [git('rev-parse', '1221dae3'), git('rev-parse', 'f6f6643'), git('rev-parse', 'c3fd38a9')],
  comparisonStartedAt: new Date().toISOString(), node: process.version,
  playwright: createRequire(playwright)('playwright/package.json').version,
};
const records = {};
const write = (filename, data) => writeFile(join(out, filename), JSON.stringify(data, null, 2) + '\n');

async function port() {
  const socket = createServer();
  await new Promise((done) => socket.listen(0, '127.0.0.1', done));
  const value = socket.address().port;
  await new Promise((done) => socket.close(done));
  return value;
}

async function startFrontend(rootDir, server, cacheDir) {
  const { default: config } = await import(pathToFileURL(join(rootDir, 'tailwind.config.js')));
  const app = await vite({
    root: rootDir, cacheDir, server,
    css: { postcss: { plugins: [
      tailwind({ ...config, content: config.content.map((item) => join(rootDir, item)) }),
      autoprefixer(),
    ] } },
  });
  await app.listen();
  return app;
}

function measure() {
  const main = document.querySelector('main');
  const heading = main.querySelector('h1');
  const crumb = document.querySelector('nav[aria-label="面包屑"]');
  const visible = (el) => el.getClientRects().length && getComputedStyle(el).visibility === 'visible';
  const all = (selector) => [...document.querySelectorAll(selector)].filter(visible);
  const box = (el) => el?.getBoundingClientRect().toJSON();
  const lines = (el) => {
    const range = new Range();
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const count = new Set();
    while (walker.nextNode()) {
      if (!walker.currentNode.textContent.trim()) continue;
      range.selectNodeContents(walker.currentNode);
      for (const rect of range.getClientRects()) count.add(Math.floor(rect.y / 5));
    }
    return count.size;
  };
  return {
    width: innerWidth,
    height: innerHeight,
    scrollWidth: document.documentElement.scrollWidth,
    mainOverflow: main.scrollWidth - main.clientWidth,
    title: heading?.innerText,
    titleFont: heading && getComputedStyle(heading).fontSize,
    crumb: crumb?.innerText,
    content: main.innerText,
    heading: box(heading),
    panel: box(heading?.closest('.panel, .card-surface')),
    main: box(main),
    crumbBox: box(crumb),
    primary: all('main button').filter((el) => {
      if (el.disabled) return false;
      const match = getComputedStyle(el).backgroundColor.match(/^rgb\((\d+), (\d+), (\d+)\)$/);
      return match && +match[1] < 65 && +match[2] < 120 && +match[3] > 145;
    }).map((el) => el.innerText),
    invalidTable: all('main th[scope=col], main td:last-child').filter((el) => lines(el) > 1 || getComputedStyle(el).whiteSpace !== 'nowrap').map((el) => el.innerText),
    tableOverflow: all('main .validation-table').map((el) => el.scrollWidth - el.clientWidth),
    extraReturn: all('main button').filter((el) => /^(返回|回到)/.test(el.innerText)).map((el) => el.innerText),
    prototypeControls: all('[data-action=toggle-demo-tray], [data-action=set-role], [title*="原型测试"]').map((el) => el.innerText),
    metrics: all('.validation-stat').map((el) => ({ value: el.innerText, numbers: getComputedStyle(el).fontVariantNumeric })),
    rootCards: all('.validation-cause summary').map((el) => ({ text: el.innerText, open: el.parentElement.open })),
  };
}

function diagnostics(page) {
  const errors = { console: [], pageerror: [], requestfailed: [] };
  page.on('console', (entry) => { if (entry.type() === 'error') errors.console.push({ text: entry.text(), location: entry.location() }); });
  page.on('pageerror', (err) => errors.pageerror.push(err.message));
  page.on('requestfailed', (request) => errors.requestfailed.push({ url: request.url(), failure: request.failure() }));
  return errors;
}

async function stable(page) {
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
  });
}

async function capture(page, name, states, folder = '', check = false) {
  await page.evaluate(() => window.scrollTo(0, 0));
  await stable(page);
  const before = await page.evaluate(measure);
  const documentBefore = await page.content();
  await page.screenshot({ path: join(out, folder, name + '.png'), caret: 'initial' });
  const after = await page.evaluate(measure);
  const documentAfter = await page.content();
  const directory = join(out, 'raw-dom', folder);
  await mkdir(directory, { recursive: true });
  await Promise.all([
    writeFile(join(directory, name + '.before.html'), documentBefore),
    writeFile(join(directory, name + '.after.html'), documentAfter),
  ]);
  states[name] = before;
  assert.deepEqual(after, before, 'screen and DOM changed during capture');
  assert.equal(documentAfter, documentBefore, 'document markup changed during capture');
  if (!check) return;
  assert.equal(before.scrollWidth, before.width, name + ' document overflow');
  assert.equal(before.mainOverflow, 0, name + ' main overflow');
  assert.equal(before.panel.x - before.main.x, 24, name + ' left gutter');
  assert.equal(before.panel.y - before.crumbBox.bottom, 24, name + ' top gutter');
  assert.ok(before.primary.length <= 1, name + ' solid blue actions');
  for (const key of ['invalidTable', 'extraReturn', 'prototypeControls']) assert.deepEqual(before[key], [], name + ' ' + key);
  assert.ok(before.tableOverflow.every((value) => value <= 1), name + ' table overflow');
  assert.ok(before.metrics.every((metric) => metric.numbers.includes('tabular-nums')), name + ' metrics typography');
  assert.doesNotMatch(before.content, /原型测试视角切换/);
}

async function post(page, route, action) {
  const pending = page.waitForResponse((res) => new URL(res.url()).pathname === '/api/v1/' + route && res.request().method() === 'POST');
  await action();
  const res = await pending;
  const raw = await res.text();
  assert.equal(res.status(), 200, raw);
  return { request: res.request().postDataJSON(), status: res.status(), response: JSON.parse(raw) };
}

function captureTraffic(page) {
  const requests = [];
  page.on('response', (response) => {
    if (!new URL(response.url()).pathname.startsWith('/api/v1/')) return;
    const request = response.request();
    requests.push((async () => ({
      method: request.method(),
      url: response.url(),
      status: response.status(),
      requestHeaders: await request.allHeaders(),
      responseHeaders: await response.allHeaders(),
      requestBody: request.postData(),
      responseBody: await response.text(),
    }))());
  });
  return () => Promise.all(requests);
}

async function database(db) {
  const code = [
    'from pathlib import Path', 'import sqlite3, sys, json',
    'db = sqlite3.connect(sys.argv[1])',
    'release = db.execute("SELECT id,version,digest,CAST(snapshot AS TEXT) FROM releases ORDER BY id,version").fetchall()',
    'edges = db.execute("SELECT source_id,source_version,CAST(use_json AS TEXT) FROM asset_reference_index WHERE source_type=\'scenario\' ORDER BY source_id,source_version,use_json").fetchall()',
    'dir = Path(sys.argv[1] + ".bundles")',
    'print(json.dumps({"releases": release, "release_edges": edges, "bundles": [json.loads(path.read_bytes()) for path in sorted(dir.glob("*/*.json"))]}))',
  ].join('\n');
  return JSON.parse(execFileSync(python, ['-c', code, db], { encoding: 'utf8', cwd: root }));
}

async function swapReports(data, source) {
  const next = join(data, 'evaluation.next.json');
  await writeFile(next, await readFile(join(data, source)));
  await rename(next, join(data, 'evaluation.json'));
}

async function deliberatelyRejected(browser, url, viewport, source, incomplete) {
  const page = await browser.newPage({ viewport });
  const errors = diagnostics(page);
  const traffic = captureTraffic(page);
  await page.goto(url);
  const call = (body) => page.evaluate(async (snapshot_json) => {
    const res = await fetch('/api/v1/scenes/publish', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ snapshot_json }),
    });
    return { request: { snapshot_json }, status: res.status, response: await res.json() };
  }, body);
  const incompleteRejection = await call(incomplete);
  const missingReportRejection = await call(source);
  assert.equal(incompleteRejection.status, 409);
  assert.equal(missingReportRejection.status, 409);
  assert.equal(incompleteRejection.response.detail.kind, 'gate_rejected');
  assert.equal(incompleteRejection.response.detail.gate.structural.issues.length, 5);
  assert.equal(missingReportRejection.response.detail.kind, 'gate_rejected');
  assert.ok(missingReportRejection.response.detail.gate.structural.snapshot);
  assert.equal(missingReportRejection.response.detail.gate.offline[0].status, 'missing');
  await stable(page);
  evidence.failures[viewport.width] = { errors, incompleteRejection, missingReportRejection };
  await write('rejection-traffic-' + viewport.width + '.json', await traffic());
  await page.close();
}

async function product(browser, url, viewport, data, db) {
  const page = await browser.newPage({ viewport });
  const errors = diagnostics(page);
  const traffic = captureTraffic(page);
  const states = {};
  const rec = records[viewport.width] = {};
  const button = (label) => page.getByRole('button', { exact: true, name: label });
  const nav = page.getByRole('navigation', { name: '主导航' });
  const step = page.getByRole('navigation', { name: '发布向导' });
  const main = page.locator('main');
  const captureState = async (index, alt) => {
    const key = (alt ?? screens[index]) + '_' + viewport.width;
    await capture(page, key, states, '', true);
    states[key].errorCounts = Object.fromEntries(Object.entries(errors).map(([name, entries]) => [name, entries.length]));
    assert.deepEqual(errors, { console: [], pageerror: [], requestfailed: [] });
  };
  evidence.normal[viewport.width] = { errors, states };
  await page.goto(url);
  await nav.getByRole('button', { name: '评测中心' }).click();
  await page.getByRole('region', { name: '评测报告列表' }).getByRole('button').filter({ hasText: '口鼻事实扰动对照集' }).click();
  for (const [kind, sample] of [
    ['FP', 'covered-false-positive'], ['FN', 'bare-false-negative'], ['UNKNOWN', 'right'],
  ]) {
    await button(kind).click();
    const rows = page.getByRole('region', { name: '抽检样本' }).locator('tbody tr');
    assert.equal(await rows.count(), 1);
    assert.match(await rows.first().innerText(), new RegExp(sample));
  }
  await button('全部').click();
  await button('发起新评测').click();
  rec.run = await post(page, 'evaluations', () => button('提交离线评测').click());
  assert.equal(rec.run.response.report.selection.target_ref.version, '3');
  assert.equal(rec.run.response.report.status, 'failed');
  assert.equal(rec.run.response.report.precision, 0.5);
  assert.equal(rec.run.response.report.recall, 0.5);
  assert.deepEqual(rec.run.response.report.cases.map((row) => row.kind).sort(), ['FN', 'FP', 'UNKNOWN']);
  await page.getByText('离线评测已完成', { exact: false }).waitFor();
  await captureState(0);

  const blocks = page.waitForResponse((r) => new URL(r.url()).searchParams.get('kind') === 'question');
  await button('积木能力评测').click();
  const response = await blocks;
  assert.equal(response.status(), 200);
  rec.blocks = await response.json();
  await page.getByRole('region', { name: '评测报告列表' }).getByRole('button').filter({ hasText: 'wheel_on_tactile_paving' }).click();
  assert.match(await page.getByRole('region', { name: '抽检样本' }).innerText(), /right bicycle/);
  const fieldReport = rec.blocks.find((row) => row.selection.field_key === 'wheel_on_tactile_paving');
  assert.equal(fieldReport.status, 'failed');
  assert.equal(fieldReport.precision, 0.5);
  assert.equal(fieldReport.recall, 1);
  assert.deepEqual(fieldReport.cases.map(({ kind, observed, expected }) => [kind, observed, expected]), [['FP', 'true', 'false']]);
  await button('发起新评测').click();
  rec.blockRun = await post(page, 'evaluations', () => button('提交离线评测').click());
  assert.deepEqual(rec.blockRun.request, fieldReport.selection);
  assert.deepEqual(rec.blockRun.response.report, fieldReport);
  await page.getByText('离线评测已完成', { exact: false }).waitFor();
  await captureState(1);

  const list = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/v1/scenes' && r.request().method() === 'GET');
  await nav.getByRole('button', { name: '场景与发布' }).click();
  rec.initialScenes = await (await list).json();
  assert.equal(rec.initialScenes.length, 2);
  await page.getByRole('region', { name: '场景列表' }).waitFor();
  await captureState(2);
  rec.databaseBefore = await database(db);

  await button('新建巡检场景').click();
  const label = '东门防护复核';
  await page.getByLabel('场景名称').fill(label);
  await page.getByLabel('场景标识').fill('east_gate_review');
  const base = rec.initialScenes.find((entry) => entry.ref.asset_id === 'synthetic_person_mask_visual').ref;
  await page.getByLabel('策略来源快照').selectOption(JSON.stringify([base.asset_id, base.version, base.content_hash]));
  await button('进入发布向导').click();
  const select = page.getByLabel('规则版本 visible_mask_absence');
  await select.waitFor();
  const choices = await select.locator('option').evaluateAll((options) => options.map((option) => option.value));
  assert.deepEqual(choices.slice(1).map((value) => JSON.parse(value)[1]), ['1', '2', '3']);
  const rows = page.getByRole('region', { name: '类别版本选择' }).getByRole('row');
  assert.equal(await rows.filter({ hasText: 'visible_mask_absence' }).count(), 1);
  assert.ok(rec.blocks.every((block) => block.dataset.name !== label && block.dataset.ref.asset_id !== 'east_gate_review'));
  assert.notEqual(rec.run.response.report.dataset.name, label);
  rec.identity = { label, choices, base };
  await captureState(2, '03b_versions');

  await select.selectOption(choices[2]);
  await post(page, 'scenes/candidate', () => button('查看清单').click());
  rec.revisionChanged = await post(page, 'scenes/gate', () => button('执行双门禁校验').click());
  assert.equal(rec.revisionChanged.response.offline[0].rule_ref.version, '2');
  assert.equal(rec.revisionChanged.response.offline[0].status, 'missing');
  assert.equal(rec.revisionChanged.response.ready, false);
  await step.getByRole('button', { name: '1. 选入规则与版本' }).click();
  await select.selectOption(choices[3]);
  await post(page, 'scenes/candidate', () => button('查看清单').click());
  rec.reportFailed = await post(page, 'scenes/gate', () => button('执行双门禁校验').click());
  assert.ok(rec.reportFailed.response.structural.snapshot);
  assert.equal(rec.reportFailed.response.ready, false);
  assert.equal(rec.reportFailed.response.offline[0].status, 'failed');
  assert.equal(rec.reportFailed.response.offline[0].evidence_digest, rec.run.response.report.evidence_digest);
  await step.getByRole('button', { name: '1. 选入规则与版本' }).click();
  await select.selectOption(choices[1]);
  const fullCandidate = await post(page, 'scenes/candidate', () => button('查看清单').click());
  const positiveSource = fullCandidate.response.snapshot_json;
  await button('执行双门禁校验').waitFor();
  await captureState(2, '03c_manifest');
  rec.preliminaryPass = await post(page, 'scenes/gate', () => button('执行双门禁校验').click());
  assert.equal(rec.preliminaryPass.response.ready, true);
  await page.getByText('两项门禁通过', { exact: true }).waitFor();
  assert.equal(await button('前往锁定发布快照').isEnabled(), true);
  await step.getByRole('button', { name: '2. 清单摘要' }).click();
  await page.getByLabel('随包纳入').uncheck();
  assert.equal(await step.getByRole('button', { name: '4. 锁定快照' }).isDisabled(), true);
  await swapReports(data, 'reports.no-mask-v1.json');
  rec.bothBlocked = await post(page, 'scenes/gate', () => button('执行双门禁校验').click());
  const issues = rec.bothBlocked.response.structural.issues;
  assert.equal(issues.length, 5);
  assert.ok(issues.every((row) => row.code === 'missing_reference'));
  assert.equal(new Set(issues.map((row) => row.reference.content_hash)).size, 1);
  assert.equal(rec.bothBlocked.response.offline[0].status, 'missing');
  await page.getByText('发现 1 个根因，波及 5 处路径').waitFor();
  assert.equal(await button('前往锁定发布快照').isDisabled(), true);
  assert.equal(await main.locator('details.validation-cause').count(), 1);
  assert.equal(await main.locator('details.validation-cause').evaluate((node) => node.open), false);
  await captureState(3);
  await main.locator('details.validation-cause summary').click();
  assert.equal(await main.locator('details.validation-cause li').count(), 5);
  for (const issue of issues) assert.ok((await main.locator('details.validation-cause li').allTextContents()).some((text) => text.includes(issue.path)));
  await captureState(3, '04b_paths');
  await step.getByRole('button', { name: '2. 清单摘要' }).click();
  await page.getByLabel('随包纳入').check();
  rec.effectBlocked = await post(page, 'scenes/gate', () => button('执行双门禁校验').click());
  assert.equal(rec.effectBlocked.request.snapshot_json, positiveSource);
  assert.ok(rec.effectBlocked.response.structural.snapshot);
  assert.equal(rec.effectBlocked.response.ready, false);
  await page.getByRole('heading', { name: /门禁 B · 离线效果 · 阻断/ }).waitFor();
  await captureState(3, '04c_effect_only');
  await deliberatelyRejected(browser, url, viewport, positiveSource, rec.bothBlocked.request.snapshot_json);
  rec.databaseAfterRejection = await database(db);
  assert.deepEqual(rec.databaseAfterRejection, rec.databaseBefore, 'rejected publish changed storage');

  await swapReports(data, 'reports.full.json');
  rec.verified = await post(page, 'scenes/gate', () => button('重新核证').click());
  assert.equal(rec.verified.request.snapshot_json, positiveSource);
  assert.equal(rec.verified.response.ready, true);
  await button('前往锁定发布快照').click();
  await captureState(3, '04d_confirm');
  rec.published = await post(page, 'scenes/publish', () => button('确认锁定发布').click());
  const receipt = rec.published.response;
  assert.equal(rec.published.request.snapshot_json, positiveSource);
  assert.equal(receipt.ref.asset_id, 'east_gate_review');
  assert.equal(receipt.snapshot.release.metadata.name, label);
  assert.deepEqual(receipt.bundles, []);
  await page.getByRole('heading', { name: label }).waitFor();
  await captureState(4);

  const read = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/v1/scenes/read');
  rec.compiled = await post(page, 'scenes/compile', () => button('提交编译出包').click());
  assert.deepEqual(rec.compiled.request.ref, receipt.ref);
  const bundle = rec.compiled.response.bundle;
  assert.equal(rec.compiled.response.compile_status, 'succeeded');
  assert.deepEqual(bundle.source_snapshot_ref, receipt.ref);
  rec.exactRead = await (await read).json();
  assert.equal(rec.exactRead.snapshot_json, receipt.snapshot_json);
  assert.deepEqual(rec.exactRead.bundles, [bundle]);
  await page.getByText(bundle.bundle_hash, { exact: true }).waitFor();
  await captureState(5);
  await page.reload();
  await nav.getByRole('button', { name: '场景与发布' }).click();
  const matching = page.getByRole('region', { name: '场景列表' }).locator('article').filter({ hasText: label });
  rec.reloadRead = await post(page, 'scenes/read', () => matching.getByRole('button', { name: '进入场景' }).click());
  await page.getByText(bundle.bundle_hash, { exact: true }).waitFor();
  assert.deepEqual(rec.reloadRead.response, rec.exactRead);
  assert.deepEqual(errors, { console: [], pageerror: [], requestfailed: [] });
  rec.databaseAfterPublish = await database(db);
  assert.deepEqual(rec.databaseAfterPublish.bundles, [bundle]);
  const persisted = rec.databaseAfterPublish.releases.find((row) => row[0] === receipt.ref.asset_id);
  assert.equal(persisted[3], receipt.snapshot_json);
  rec.seed = JSON.parse(await readFile(join(data, 'seed-provenance.json'), 'utf8'));
  await write('normal-traffic-' + viewport.width + '.json', await traffic());
  await page.close();
}

async function reference(browser, viewport) {
  const page = await browser.newPage({ viewport, ignoreHTTPSErrors: true });
  const errors = diagnostics(page);
  const states = {};
  evidence.reference[viewport.width] = { states, errors };
  if (process.env.FE3_TAILWIND_CDN) {
    await page.route('https://cdn.tailwindcss.com/3.4.17', (route) => route.fulfill({
      path: process.env.FE3_TAILWIND_CDN, contentType: 'application/javascript',
    }));
  }
  const click = (selector) => page.locator(selector).click();
  const take = async (index) => {
    await page.locator('#toast-container > *').first().waitFor({ state: 'hidden' });
    const key = screens[index] + '_' + viewport.width;
    await capture(page, key, states, 'reference');
    assert.ok(parseFloat(states[key].titleFont) >= 16 && parseFloat(states[key].titleFont) <= 18, 'prototype CSS applied');
  };
  await page.goto(pathToFileURL(join(root, prototype)).href);
  await click('aside [data-action=nav][data-nav=eval]');
  await take(0);
  await click('[data-action=eval-view][data-v=block]');
  await take(1);
  await click('aside [data-action=nav][data-nav=releases]');
  await take(2);
  await click('[data-action=rel-open][data-id=person_mask_inspection]');
  await take(3);
  await click('[data-action=sync-question-to-bundle]');
  await page.locator('[data-action=release-step][data-step="4"]').filter({ hasText: '前往锁定发布快照' }).click();
  await click('[data-action=confirm-publish-scenario]');
  await page.locator('[data-action=trigger-compile]').waitFor();
  await take(4);
  await click('[data-action=trigger-compile]');
  await page.getByText(/bundle_person_mask_inspection/).waitFor();
  await take(5);
  await page.close();
}

const temp = await mkdtemp(join(tmpdir(), 'jimu-fe3-'));
let browser, api, server;
function deprecateQuestion(db, question) {
  const code = [
    'import sys', 'from jimu.contracts import AssetVersionRef', 'from jimu.control_plane import AssetLibrary',
    'AssetLibrary(sys.argv[1]).deprecate("question", AssetVersionRef.model_validate_json(sys.argv[2]))',
  ].join('\n');
  execFileSync(python, ['-c', code, db, JSON.stringify(question)], {
    cwd: root, env: { ...process.env, PYTHONPATH: join(root, 'src') },
  });
}
async function stop() {
  await server?.close();
  server = undefined;
  if (api && api.exitCode === null && api.signalCode === null) {
    const exited = new Promise((done) => api.once('exit', done));
    api.kill();
    await exited;
  }
  api = undefined;
}
try {
  assert.equal(git('status', '--porcelain', '--', 'src', 'tests', 'frontend', 'docs', 'examples'), '');
  assert.equal(git('diff', evidence.source, 'HEAD', '--', 'src', 'tests', 'frontend', 'docs', 'examples'), '');
  evidence.tree = git('rev-parse', evidence.source + '^{tree}');
  evidence.python = execFileSync(python, ['-c', 'import sys, fastapi, pydantic; print(sys.version); print("FastAPI", fastapi.__version__, "Pydantic", pydantic.__version__)'], { encoding: 'utf8' }).trim();
  await mkdir(out, { recursive: true });
  await mkdir(join(out, 'reference'), { recursive: true });
  await mkdir(join(out, 'r1'), { recursive: true });
  browser = await chromium.launch();
  evidence.chromium = browser.version();
  const errors = [];
  for (const viewport of sizes) {
    try { await reference(browser, viewport); }
    catch (error) { errors.push(error); console.error(viewport, 'prototype', error); }
  }
  for (const r3 of [false, true]) for (const viewport of sizes) {
    const data = join(temp, String(viewport.width) + (r3 ? '-r3' : ''));
    await mkdir(data);
    const apiPort = await port();
    const apiUrl = 'http://127.0.0.1:' + apiPort;
    const db = join(data, 'library.sqlite');
    api = spawn(python, [join(here, 'serve.py')], {
      cwd: root, stdio: 'inherit',
      env: { ...process.env, FE3_R3_SEED: r3 ? '1' : '0', JIMU_ASSET_DB: db, JIMU_DEV_PORT: String(apiPort), PYTHONPATH: join(root, 'src') },
    });
    let ready = false;
    for (let i = 0; i < 100; i++) {
      assert.equal(api.exitCode, null, 'isolated API exited');
      if ((await fetch(apiUrl + '/api/v1/scenes').catch(() => null))?.ok) {
        ready = true;
        break;
      }
      await new Promise((done) => setTimeout(done, 100));
    }
    assert.ok(ready, 'isolated API readiness');
    server = await startFrontend(
      frontend, { host: '127.0.0.1', port: await port(), proxy: { '/api': apiUrl } }, join(data, 'vite-cache'),
    );
    const url = server.resolvedUrls.local[0];
    const context = { browser, url, api: apiUrl, viewport, data, db, database, capture, diagnostics, captureTraffic, stable, write, deprecateQuestion };
    if (r3) {
      try { await scenePublishRecovery(context); }
      catch (error) { errors.push(error); console.error(viewport, 'R3', error); }
      await stop();
      continue;
    }
    try {
      await product(browser, url, viewport, data, db);
      // Each regression records its own result so the other can still run after an assertion failure.
      try { await sceneNavigationRegression(context); }
      catch (error) { errors.push(error); console.error(viewport, 'R1', error); }
      try { await sceneConflictRegression(context); }
      catch (error) { errors.push(error); console.error(viewport, 'R2', error); }
    }
    catch (error) { errors.push(error); console.error(viewport, 'product', error); }
    await stop();
  }
  assert.equal(errors.length, 0, 'see individual browser failures in the run log');
} finally {
  await write('dom.json', evidence);
  await write('http.json', records);
  await browser?.close();
  await stop();
  await rm(temp, { recursive: true, force: true });
}
