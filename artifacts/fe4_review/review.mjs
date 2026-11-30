import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { createServer } from 'node:net';
import { createWriteStream } from 'node:fs';
import { once } from 'node:events';
import { copyFile, mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = fileURLToPath(new URL('.', import.meta.url));
const root = resolve(here, '../..');
const frontend = join(root, 'frontend');
const loadFrontend = createRequire(join(frontend, 'package.json'));
const loadBrowser = createRequire(resolve(process.env.FE4_PLAYWRIGHT || execFileSync('which', ['playwright'], { encoding: 'utf8' }).trim()));
const { chromium } = loadBrowser('playwright');
const { createServer: vite } = await import(pathToFileURL(loadFrontend.resolve('vite')));
const tailwind = loadFrontend('tailwindcss');
const autoprefixer = loadFrontend('autoprefixer');
const { default: tailwindConfig } = await import(pathToFileURL(join(frontend, 'tailwind.config.js')));
const python = process.env.JIMU_PYTHON || join(root, '.venv/bin/python');
const out = resolve(process.env.FE4_OUT || join(here, 'browser'));
const prototype = 'docs/ui/jimu_v3_1_workbench.html';
const working = await mkdtemp(join(tmpdir(), 'jimu-fe4-'));
const git = (...args) => execFileSync('git', args, { cwd: root, encoding: 'utf8' }).trim();
const write = (path, data) => writeFile(path, JSON.stringify(data, null, 2) + '\n');
const results = { sha: git('rev-parse', 'HEAD'), tree: git('rev-parse', 'HEAD^{tree}'), prototype: git('rev-parse', `HEAD:${prototype}`), states: {} };
const key = (ref) => JSON.stringify([ref.asset_id, ref.version, ref.content_hash]);
const widths = [[1440, 900], [1280, 800]];
await mkdir(out, { recursive: true });
if (process.env.FE4_PRODUCT) assert.equal(results.sha, process.env.FE4_PRODUCT);
assert.equal(git('diff', '--name-only', 'HEAD', '--', 'frontend', 'src', 'tests', 'docs'), '');

async function freePort() {
  const socket = createServer();
  await new Promise((done) => socket.listen(0, '127.0.0.1', done));
  const value = socket.address().port;
  await new Promise((done) => socket.close(done));
  return value;
}

async function services(directory, controlled = false) {
  await mkdir(directory, { recursive: true });
  const port = await freePort();
  const backend = `http://127.0.0.1:${port}`;
  const api = spawn(python, [join(here, 'serve.py')], { cwd: root, env: {
    ...process.env, PYTHONPATH: `${join(root, 'src')}:${root}`, JIMU_ASSET_DB: join(directory, 'library.sqlite'),
    JIMU_DEV_PORT: String(port), FE4_CONTROLLED_FEEDBACK: controlled ? '1' : '0', FE3_R3_SEED: '0',
  } });
  const logfile = createWriteStream(join(directory, 'fastapi.log'));
  api.stdout.pipe(logfile, { end: false });
  api.stderr.pipe(logfile, { end: false });
  let ready = false;
  for (let count = 0; count < 200 && api.exitCode === null; count += 1) {
    try {
      if ((await fetch(backend + '/openapi.json')).ok) { ready = true; break; }
    } catch { /* The server is still starting. */ }
    await new Promise((done) => setTimeout(done, 150));
  }
  if (!ready) { api.kill(); throw new Error(`FastAPI did not start. See ${directory}/fastapi.log`); }
  const app = await vite({ root: frontend, cacheDir: join(working, 'vite'), server: {
    host: '127.0.0.1', port: await freePort(), strictPort: true, proxy: { '/api': backend },
  }, css: { postcss: { plugins: [
    tailwind({ ...tailwindConfig, content: tailwindConfig.content.map((item) => join(frontend, item)) }),
    autoprefixer(),
  ] } } });
  await app.listen();
  return { url: app.resolvedUrls.local[0], backend, async close() {
    await app.close();
    if (api.exitCode === null && api.signalCode === null) {
      const stopped = once(api, 'close');
      api.kill();
      await stopped;
    }
    logfile.end();
  } };
}

function observe(page) {
  const events = [], consoleErrors = [], pageErrors = [];
  page.on('console', (message) => { if (message.type() === 'error') consoleErrors.push(message.text()); });
  page.on('pageerror', (error) => pageErrors.push(String(error)));
  page.on('response', (response) => {
    if (!new URL(response.url()).pathname.startsWith('/api/')) return;
    events.push((async () => ({ path: new URL(response.url()).pathname, method: response.request().method(),
      status: response.status(), request: response.request().postDataJSON(), body: await response.text().catch(String) }))());
  });
  return { consoleErrors, pageErrors, http: () => Promise.all(events) };
}

function measure() {
  const visible = (node) => node.getClientRects().length > 0 && getComputedStyle(node).visibility === 'visible';
  const root = document.querySelector('main') || document.body;
  const nodes = (selector) => [...root.querySelectorAll(selector)].filter(visible);
  const rect = (node) => node?.getBoundingClientRect().toJSON();
  return {
    title: nodes('h1')[0]?.textContent, heading: rect(nodes('h1')[0]),
    crumb: rect(nodes('.crumbbar')[0]), width: innerWidth, scrollWidth: document.documentElement.scrollWidth,
    height: innerHeight, scrollHeight: document.documentElement.scrollHeight,
    returnBars: nodes('.return-bar, .back-bar, .return-context').length,
    primary: nodes('button').filter((button) => {
      const [r, g, b] = getComputedStyle(button).backgroundColor.match(/\d+/g)?.slice(0, 3).map(Number) ?? [];
      const box = button.getBoundingClientRect();
      return r < 90 && g < 130 && b > 155 && box.bottom > 0 && box.top < innerHeight;
    }).map((node) => node.textContent),
    headers: nodes('table thead th').map((row) => ({ label: row.textContent, whiteSpace: getComputedStyle(row).whiteSpace })),
    actions: nodes('.inspection-row-actions').map((row) => ({ label: row.textContent, whiteSpace: getComputedStyle(row).whiteSpace })),
    diff: nodes('.inspection-diff[aria-label="结构化提示词行级差异"] > code').map((line) => ({
      text: line.textContent.slice(0, -1), cls: line.className, background: getComputedStyle(line).backgroundColor,
    })),
    floatingPrototypeControl: [...document.querySelectorAll('button')].filter(visible).some((node) => /原型测试视角/.test(node.textContent)),
  };
}

async function capture(page, directory, name, check = true) {
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.evaluate(() => document.fonts.ready);
  const state = await page.evaluate(measure);
  await page.screenshot({ path: join(directory, `${name}.png`), animations: 'disabled' });
  if (state.scrollHeight > state.height && name.match(/deployment|impact|overview|feedback/)) {
    await page.screenshot({ path: join(directory, `${name}.full.png`), fullPage: true, animations: 'disabled' });
  }
  await writeFile(join(directory, `${name}.html`), await page.content());
  await write(join(directory, `${name}.json`), state);
  if (check) {
    assert.ok(state.scrollWidth <= state.width, `${name}: horizontal page overflow`);
    assert.ok(state.primary.length <= 1, `${name}: ${state.primary.join(' / ')}`);
    assert.equal(state.floatingPrototypeControl, false);
    assert.equal(state.returnBars, 0);
    if (name.match(/overview|impact|deployment/)) {
      assert.ok(state.headers.concat(state.actions).every((node) => node.whiteSpace === 'nowrap'));
      assert.ok(state.heading && state.crumb && state.heading.top - state.crumb.bottom < 55, `${name}: title spacing`);
    }
  }
  return state;
}

function response(page, path, method = 'POST') {
  return page.waitForResponse((item) => new URL(item.url()).pathname === `/api/v1/${path}` && item.request().method() === method);
}

async function call(page, path, action, { method = 'POST', status = 200 } = {}) {
  const pending = response(page, path, method);
  await action();
  const reply = await pending;
  const body = await reply.text();
  assert.equal(reply.status(), status, body);
  return { request: reply.request().postDataJSON(), response: JSON.parse(body) };
}

function controls(page) {
  return {
    button: (name) => page.getByRole('button', { name, exact: true }),
    nav: (name) => page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name, exact: true }),
    label: (name) => page.getByLabel(name).and(page.locator('input, select')),
    crumb: (name) => page.getByRole('navigation', { name: '面包屑' }).getByRole('button', { name, exact: true }),
  };
}

async function normal(browser, viewport, service, directory) {
  const page = await browser.newPage({ viewport });
  const { button, nav, label, crumb } = controls(page);
  const diagnostics = observe(page);
  const ledger = {};
  const overview = page.getByRole('region', { name: '巡检项全景清单' });
  try {
    await page.goto(service.url);
    await overview.waitFor();
    await capture(page, directory, '01-overview');
    ledger.before = await (await fetch(`${service.backend}/api/v1/inspection/overview`)).json();
    const rule = ledger.before.rows.find((row) => row.offline.dataset_ref?.asset_id === 'mask_visual_anchor_labels'
      && row.rule_ref.version === '1');
    assert.ok(rule?.offline.dataset_ref);
    await label('筛选规则').fill(rule.rule_ref.asset_id);
    const exact = overview.getByRole('row').filter({ hasText: `${rule.rule_ref.asset_id}@1` });
    await exact.getByRole('button', { name: '规则', exact: true }).click();
    await page.getByRole('heading', { name: /判定 AST/ }).waitFor();
    await button('以此版本创建修订').click();
    await page.getByText('AST 校验通过', { exact: true }).waitFor();
    await label('face_assessable').selectOption('unknown');
    await label('mask_absent').selectOption('false');
    ledger.trial = await call(page, 'rules/trials', () => button('试算此组事实').click());
    assert.equal(ledger.trial.response[0].result.judgment.status, 'UNCERTAIN');
    await page.locator('.trial-result[data-truth=unknown]').waitFor();
    await capture(page, directory, '02-rule-trial');
    await crumb('巡检项总览').click();
    await button('丢弃并离开').click();
    assert.equal(await label('筛选规则').inputValue(), rule.rule_ref.asset_id);
    await exact.getByRole('button', { name: '评测', exact: true }).click();
    await button('发起新评测').click();
    ledger.evaluation = await call(page, 'evaluations', () => button('提交离线评测').click());
    assert.deepEqual(ledger.evaluation.request.target_ref, rule.rule_ref);
    assert.deepEqual(ledger.evaluation.request.dataset_ref, rule.offline.dataset_ref);
    assert.equal(ledger.evaluation.response.report.status, 'passed');
    await page.getByText(/离线评测已完成/).waitFor();
    await capture(page, directory, '03-evaluation');
    await crumb('巡检项总览').click();
    await button('新建场景').click();
    await label('场景名称').fill('东门防护巡检 · 工程验证');
    await label('场景标识').fill('fe4_east_gate');
    const base = rule.releases.find((row) => row.active).ref;
    await label('策略来源快照').selectOption(key(base));
    await button('进入发布向导').click();
    const select = label('规则版本 visible_mask_absence');
    const choices = await select.locator('option').evaluateAll((options) => options.map((option) => option.value));
    const revisionTwo = choices.find((value) => value && JSON.parse(value)[1] === '2');
    await select.selectOption(revisionTwo);
    await call(page, 'scenes/candidate', () => button('查看清单').click());
    ledger.blocked = await call(page, 'scenes/gate', () => button('执行双门禁校验').click());
    assert.equal(ledger.blocked.response.ready, false);
    assert.equal(ledger.blocked.response.offline[0].status, 'missing');
    await page.getByRole('heading', { name: /门禁 B.*阻断/ }).waitFor();
    await capture(page, directory, '04-blocked-gate');
    await button('1. 选入规则与版本').click();
    await select.selectOption(key(rule.rule_ref));
    await call(page, 'scenes/candidate', () => button('查看清单').click());
    await label('随包纳入').uncheck();
    ledger.structuralBlocked = await call(page, 'scenes/gate', () => button('执行双门禁校验').click());
    assert.ok(ledger.structuralBlocked.response.structural.issues.length > 0);
    await button('2. 清单摘要').click();
    await label('随包纳入').check();
    ledger.ready = await call(page, 'scenes/gate', () => button('执行双门禁校验').click());
    assert.equal(ledger.ready.response.ready, true);
    await button('前往锁定发布快照').click();
    ledger.publish = await call(page, 'scenes/publish', () => button('确认锁定发布').click());
    const release = ledger.publish.response.ref;
    assert.equal(release.asset_id, 'fe4_east_gate');
    await page.getByRole('heading', { name: '东门防护巡检 · 工程验证' }).waitFor();
    await capture(page, directory, '05-published');
    ledger.compile = await call(page, 'scenes/compile', () => button('提交编译出包').click());
    const bundle = ledger.compile.response.bundle;
    assert.deepEqual(bundle.source_snapshot_ref, release);
    await button('前往部署与策略').click();
    await page.getByText('现场回流未接入', { exact: true }).waitFor();
    await label('审批 Bundle 摘要').waitFor();
    assert.equal(await label('审批 Bundle 摘要').inputValue(), bundle.bundle_hash);
    await page.getByText('暂无宿主绑定回执。', { exact: true }).waitFor();
    assert.equal(await page.locator('.inspection-runtime-kpis').count(), 0);
    await capture(page, directory, '05b-deployment-empty');
    ledger.bind = await call(page, 'operations/bind', () => button('批准并绑定部署').click());
    assert.deepEqual(ledger.bind.response.trace.build.release_ref, release);
    assert.equal(ledger.bind.response.trace.build.bundle_digest, bundle.bundle_hash);
    assert.ok(ledger.bind.response.policy.deployment.deployment_digest);
    await page.getByText('已绑定并回读宿主登记').waitFor();
    await label('项目 / 区域').fill('东门工程验证');
    await label('点位标识').fill('东门 A-17');
    await label('生效时段（含时区）').fill('08:00–18:00 Asia/Shanghai');
    await label('告警级别').selectOption('high');
    await label('运维期望 Unknown 处置').selectOption('recapture');
    ledger.point = await call(page, 'operations/point', () => button('保存点位配置').click(), { method: 'PUT' });
    assert.equal(ledger.point.response.revision, 1);
    assert.equal(ledger.point.response.desired_unknown_policy, 'recapture');
    assert.equal(ledger.bind.response.policy.unknown_policy, 'manual_review');
    await page.getByText(/已保存并回读配置/).waitFor();
    assert.equal(await page.locator('.inspection-runtime-kpis').count(), 0);
    await capture(page, directory, '06-deployment-missing-source');
    await button('N01→N06 链路说明').click();
    await page.getByRole('dialog', { name: 'N01→N06 运行链路' }).waitFor();
    await capture(page, directory, '07-pipeline-dialog', false);
    await page.keyboard.press('Escape');
    assert.equal(await button('N01→N06 链路说明').evaluate((node) => node === document.activeElement), true);
    await nav('巡检项总览').click();
    await exact.getByRole('button', { name: '策略 东门工程验证 / 东门 A-17', exact: true }).click();
    await label('点位标识').waitFor();
    assert.equal(await label('点位标识').inputValue(), '东门 A-17');
    await capture(page, directory, '08-deployment-readback');
    ledger.operationsReadback = await (await fetch(`${service.backend}/api/v1/operations`)).json();
    assert.ok(ledger.operationsReadback.attempts.some((entry) => entry.trace.binding.attempt_digest === ledger.bind.response.trace.binding.attempt_digest));
    assert.deepEqual(ledger.operationsReadback.points, [ledger.point.response]);

    await nav('版本与影响').click();
    const mask = 'person_mask_observation';
    await label('业务标识').selectOption(mask);
    const maskBefore = await label('基准版本').inputValue();
    await label('基准版本').selectOption('');
    const impact = await call(page, 'inspection/impact', () => label('基准版本').selectOption(maskBefore));
    ledger.impact = impact;
    assert.equal(impact.response.diff.before.asset_id, mask);
    assert.deepEqual(impact.response.fields, [{ field_key: 'mask_absent', change: 'removed' }]);
    assert.ok(impact.response.rule_paths.some((row) => row.field_key === 'mask_absent' && row.path.includes('ast_definition')));
    assert.equal(impact.response.points.length, 1);
    assert.deepEqual(impact.response.points[0].release_ref, release);
    await page.getByRole('heading', { name: '二、结构化提示词行级 Diff' }).waitFor();
    const state = await capture(page, directory, '09-impact-prompt');
    assert.deepEqual(state.diff.map((line) => line.text), impact.response.diff.prompt_diff);
    assert.ok(state.diff.some((line) => line.cls === 'removed' && line.background === 'rgb(254, 242, 242)'));
    assert.ok(state.diff.some((line) => line.cls === 'added' && line.background === 'rgb(236, 253, 245)'));
    const other = await label('业务标识').locator('option').evaluateAll((rows) => rows.map((row) => row.value).find((id) => id !== 'person_mask_observation'));
    ledger.otherImpact = await call(page, 'inspection/impact', () => label('业务标识').selectOption(other));
    assert.ok(ledger.otherImpact.response.diff.prompt_diff.some((line) => line.startsWith(' ')));
    assert.equal(ledger.otherImpact.response.points.length, 0);
    await page.getByText('两份版本暂无已配置部署点位。').waitFor();
    await capture(page, directory, '10-impact-second-asset');
    await label('基准版本').selectOption('');
    await page.getByText(/尚未选择基准版本/).waitFor();
    assert.equal(await page.getByRole('heading', { name: '一、字段差异' }).count(), 0);
    const target = await label('目标版本').inputValue();
    ledger.same = await call(page, 'inspection/impact', () => label('基准版本').selectOption(target));
    assert.deepEqual(ledger.same.response.diff.prompt_diff, []);
    await page.getByText('同一版本', { exact: true }).waitFor();
    await label('资产类型').selectOption('prompt_master');
    await page.getByText(/尚未选择基准版本/).waitFor();
    await capture(page, directory, '11-impact-single-version');
    assert.deepEqual(diagnostics.consoleErrors, []);
    assert.deepEqual(diagnostics.pageErrors, []);
    return { release, bundle, point: ledger.point.response, mask, other };
  } catch (err) {
    await capture(page, directory, 'interrupted-state', false);
    throw err;
  } finally {
    await write(join(directory, 'normal-records.json'), ledger);
    await write(join(directory, 'normal-http.json'), await diagnostics.http());
    await write(join(directory, 'normal-errors.json'), { console: diagnostics.consoleErrors, page: diagnostics.pageErrors });
    await page.close();
  }
}

async function rejection(browser, viewport, service, directory, proof) {
  const page = await browser.newPage({ viewport });
  const { button, nav, label } = controls(page);
  const diagnostics = observe(page);
  let denied, conflict, oldImpact, newImpact;
  try {
    await page.goto(service.url);
    await nav('部署与策略').click();
    await label('发布场景').selectOption(key(proof.release));
    await label('审批 Bundle 摘要').fill('sha256:' + '0'.repeat(64));
    denied = await call(page, 'operations/bind', () => button('批准并绑定部署').click());
    assert.equal(denied.response.policy, null);
    assert.equal(denied.response.trace.binding.outcome.code, 'BUNDLE_DIGEST_MISMATCH');
    await page.getByText(/绑定拒绝/).first().waitFor();
    await page.getByRole('alert').getByText('查看完整回执').click();
    await capture(page, directory, '12-binding-rejection');

    conflict = await call(page, 'operations/point', () => page.evaluate(async (point) => {
      const { revision, ...settings } = point;
      return (await fetch('/api/v1/operations/point', { method: 'PUT', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ expected_revision: revision - 1, settings }) })).status;
    }, proof.point), { method: 'PUT', status: 409 });
    assert.equal(conflict.response.detail, 'point_settings_revision_conflict');
    const readback = await (await fetch(`${service.backend}/api/v1/operations`)).json();
    assert.deepEqual(readback.points, [proof.point]);
    assert.ok(readback.attempts.some((row) => row.trace.binding.attempt_digest === denied.response.trace.binding.attempt_digest));

    let fetched, releaseOld, delivered;
    const pending = new Promise((done) => { fetched = done; });
    const hold = new Promise((done) => { releaseOld = done; });
    const finished = new Promise((done) => { delivered = done; });
    await page.route('**/api/v1/inspection/impact', async (route) => {
      if (route.request().postDataJSON().before.asset_id !== proof.mask) return route.continue();
      try {
        const real = await route.fetch();
        oldImpact = await real.json();
        fetched();
        await hold;
        await route.fulfill({ response: real });
      } catch (err) { oldImpact = { ...oldImpact, browserDiscarded: String(err) }; }
      finally { delivered(); }
    });
    await nav('版本与影响').click();
    await label('业务标识').selectOption(proof.mask);
    await pending;
    newImpact = await call(page, 'inspection/impact', () => label('业务标识').selectOption(proof.other));
    releaseOld();
    await finished;
    await page.getByText('两份版本暂无已配置部署点位。').waitFor();
    const stale = await capture(page, directory, '13-impact-delayed-response');
    assert.equal(newImpact.response.diff.before.asset_id, proof.other);
    assert.equal(oldImpact.diff.before.asset_id, proof.mask);
    assert.deepEqual(stale.diff.map((line) => line.text), newImpact.response.diff.prompt_diff);
    assert.deepEqual(diagnostics.pageErrors, []);
  } finally {
    await write(join(directory, 'rejection-records.json'), { denied, conflict, oldImpact, newImpact });
    await write(join(directory, 'rejection-http.json'), await diagnostics.http());
    await write(join(directory, 'rejection-errors.json'), { console: diagnostics.consoleErrors, page: diagnostics.pageErrors });
    await page.close();
  }
}

async function controlledFeedback(browser, viewport, service, directory) {
  const page = await browser.newPage({ viewport });
  const { nav, label } = controls(page);
  const diagnostics = observe(page);
  try {
    await page.goto(service.url);
    await nav('部署与策略').click();
    const attempts = label('绑定回执');
    await attempts.locator('option').nth(1).waitFor({ state: 'attached' });
    const record = await call(page, 'operations/feedback', () => attempts.selectOption({ index: 1 }));
    const index = JSON.parse(await readFile(join(directory, 'index.json'), 'utf8'));
    const archive = JSON.parse(await readFile(join(directory, 'archive-readback.json'), 'utf8'));
    const [a, b, c] = record.response.points;
    assert.equal(record.response.origin, 'controlled');
    assert.equal(a.status, 'verified');
    assert.equal(b.status, 'zero');
    assert.equal(c.status, 'coverage_missing');
    assert.equal(a.records[0].execution_id, index.events[0].execution_id);
    assert.equal(a.records[0].execution_id, archive.admission.task.execution_id);
    assert.equal(a.deployment_digest, archive.admission.task.deployment_digest);
    assert.equal(a.records[0].rule_evaluations, archive.result.rule_evaluation_count);
    assert.deepEqual(b.records, []);
    assert.deepEqual(c.records, []);
    await page.getByText(/受控工程数据/).waitFor();
    await page.getByText(/A 有档案 · 完整覆盖/).click();
    await capture(page, directory, '14-controlled-feedback');
    assert.deepEqual(diagnostics.consoleErrors, []);
    assert.deepEqual(diagnostics.pageErrors, []);
    await write(join(directory, 'feedback-reconciled.json'), record);
  } finally {
    await write(join(directory, 'feedback-http.json'), await diagnostics.http());
    await page.close();
  }
}

async function reference(browser, viewport, directory) {
  const page = await browser.newPage({ viewport, ignoreHTTPSErrors: true });
  try {
    if (process.env.FE4_TAILWIND_CDN) {
      await page.route('https://cdn.tailwindcss.com/3.4.17', (route) => route.fulfill({ path: process.env.FE4_TAILWIND_CDN, contentType: 'application/javascript' }));
    }
    await page.goto(pathToFileURL(join(root, prototype)).href);
    const nav = (id) => page.locator(`aside [data-action=nav][data-nav=${id}]`).click();
    await nav('overview');
    const overview = await capture(page, directory, 'reference-overview', false);
    assert.match(overview.title, /巡检项全景/);
    assert.ok(overview.heading.height > 15 && overview.heading.height < 33, 'reference CSS must be loaded');
    await nav('deploy');
    await capture(page, directory, 'reference-deployment', false);
    await page.locator('aside [data-action=open-pipeline-help]').click();
    await capture(page, directory, 'reference-pipeline-dialog', false);
    await page.keyboard.press('Escape');
    const close = page.locator('[data-action=close-overlay]').first();
    if (await close.isVisible()) await close.click();
    await nav('impact');
    await capture(page, directory, 'reference-impact', false);
  } finally { await page.close(); }
}

let browser;
try {
  browser = await chromium.launch({ headless: true, ...(process.env.FE4_CHROMIUM ? { executablePath: process.env.FE4_CHROMIUM } : {}) });
  results.browser = browser.version();
  for (const [width, height] of widths) {
    const viewport = { width, height };
    const directory = join(out, `${width}x${height}`);
    await mkdir(directory, { recursive: true });
    const stateDirectory = join(working, `normal-${width}`);
    const run = await services(stateDirectory);
    try {
      const proof = await normal(browser, viewport, run, directory);
      await rejection(browser, viewport, run, directory, proof);
      const providerCalls = await readFile(join(working, `normal-${width}`, 'binding-dispatch.log'), 'utf8').catch((err) => {
          if (err.code === 'ENOENT') return '';
          throw err;
      });
      await write(join(directory, 'no-binding-dispatch.json'), { providerCalls });
      assert.equal(providerCalls, '');
    } finally {
      await run.close();
      await copyFile(join(stateDirectory, 'fastapi.log'), join(directory, 'normal-fastapi.log'));
      await copyFile(join(stateDirectory, 'seed-provenance.json'), join(directory, 'seed-provenance.json'));
    }
    const controlled = join(directory, 'controlled');
    const runControlled = await services(controlled, true);
    try { await controlledFeedback(browser, viewport, runControlled, controlled); }
    finally { await runControlled.close(); }
    await reference(browser, viewport, directory);
    results.states[width] = 'passed';
  }
} finally {
  await write(join(out, 'run.json'), { ...results, working });
  await browser?.close();
}
