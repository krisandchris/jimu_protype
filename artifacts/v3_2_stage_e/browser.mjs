import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { openSync } from 'node:fs';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { setTimeout } from 'node:timers/promises';
import { gzipSync } from 'node:zlib';

const { chromium } = createRequire(process.env.JIMU_PLAYWRIGHT)('playwright');
const state = process.env.JIMU_STAGE_E_STATE;
const output = process.env.JIMU_STAGE_E_OUTPUT;
const apiPort = Number(process.env.JIMU_STAGE_E_API_PORT ?? 24901);
const webPort = Number(process.env.JIMU_STAGE_E_WEB_PORT ?? 24902);
const prototypePort = Number(process.env.JIMU_STAGE_E_PROTOTYPE_PORT ?? 24903);
const backend = `http://127.0.0.1:${apiPort}`;
const web = `http://127.0.0.1:${webPort}`;
const prototype = `http://127.0.0.1:${prototypePort}/jimu_v3_2_workbench.html`;
const route = '/api/v1/';
const python = '.venv/bin/python';
const locks = JSON.parse(await readFile(join(state, 'locks.json')));
const runtime = JSON.parse(await readFile(join(state, 'runtime.json')));
const engineering = JSON.parse(await readFile(join(state, 'engineering.json')));
const tailwind = await readFile(process.env.JIMU_TAILWIND);
const processes = new Set();
const network = [];
const pageErrors = [];
const pendingResponses = new Set();
const env = {
  ...process.env, JIMU_ASSET_DB: join(state, 'assets.sqlite'), JIMU_OFFLINE_EVIDENCE: join(state, 'rule-labels.json'),
  JIMU_EVALUATION_DATASETS: join(state, 'datasets.json'), JIMU_OBSERVATION_EVIDENCE: join(state, 'question-labels.json'),
  JIMU_SCENE_ENGINEERING: join(state, 'engineering.json'), JIMU_DEPLOYMENT_DB: join(state, 'deployment.sqlite'),
  JIMU_POLICY_DB: join(state, 'policy.sqlite'), JIMU_OPERATIONS_DB: join(state, 'points.sqlite'),
  JIMU_REGISTRY_FACTORY: 'tests.host.deployment_fixture:installed', JIMU_TEST_DISPATCH_LOG: join(state, 'bind-dispatch.txt'),
  JIMU_EXECUTION_INDEX: join(state, 'index.json'), JIMU_EXECUTION_ARCHIVE: join(state, 'archive'),
};
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM, headless: true });
const summary = { start: new Date().toISOString(), browser: browser.version(), ports: { apiPort, webPort, prototypePort }, viewports: {}, proofs: {} };
const button = (page, name) => page.getByRole('button', { name, exact: typeof name === 'string' });
const heading = (page, name) => page.getByRole('heading', { name, exact: typeof name === 'string' });
const link = (page, name) => page.getByRole('link', { name, exact: typeof name === 'string' });
const exact = (row) => ({ asset_id: row.rule_id ?? row.question_id ?? row.subject_id, version: row.version, content_hash: row.content_hash });
const key = (ref) => JSON.stringify([ref.asset_id, ref.version, ref.content_hash]);
const sha = (bytes) => createHash('sha256').update(bytes).digest('hex');
const readState = (name) => readFile(join(state, name)).catch((error) => {
  if (error.code === 'ENOENT') return null;
  throw error;
});
const hashes = async () => Object.fromEntries(await Promise.all(['assets.sqlite', 'policy.sqlite', 'deployment.sqlite', 'points.sqlite'].map(async (name) => {
  const contents = await readState(name);
  return [name, contents && sha(contents)];
})));
const store = (name, value) => writeFile(join(output, name), JSON.stringify(value, null, 2) + '\n');
const cleanDraft = { precision: { metric: 'precision', operator: 'gte', threshold: 0.8, enabled: true } };
const approvals = (ref, bundle) => ({
  release_ref: ref, bundle_digest: bundle.bundle_hash, unknown_policy: 'manual_review',
  approval: { expected_bundle_digest: bundle.bundle_hash, policy_lock: bundle.policy_lock },
});

function launch(command, args, runtimeEnv, label, cwd) {
  const out = openSync(join(output, label + '.log'), 'w');
  const child = spawn(command, args, { stdio: ['ignore', out, out], env: runtimeEnv, cwd });
  processes.add(child);
  child.on('exit', () => processes.delete(child));
  return child;
}
async function stop(child) {
  if (child.exitCode !== null || child.signalCode !== null) return;
  const stopped = once(child, 'exit');
  child.kill();
  await stopped;
}
async function ready(url) {
  for (let i = 0; i < 90; i++) {
    try { if ((await fetch(url)).ok) return; } catch { /* server starting */ }
    await setTimeout(100);
  }
  throw new Error('Server is unavailable: ' + url);
}
let apiServer;
async function restart(label, source = {}) {
  if (apiServer) await stop(apiServer);
  const current = { ...env, ...source };
  apiServer = launch('.venv/bin/uvicorn', ['jimu_host.workbench_app:factory', '--factory', '--host', '127.0.0.1', '--port', String(apiPort)], current, label);
  await ready(backend + '/openapi.json');
}

function control(command, input) {
  const result = spawnSync(python, ['artifacts/v3_2_stage_e/controlled.py', command], { encoding: 'utf8', env, input });
  assert.equal(result.status, 0, result.stderr);
  return result.stdout ? JSON.parse(result.stdout) : undefined;
}
async function api(path, data, status = 200, method = data === undefined ? 'GET' : 'POST') {
  const response = await fetch(web + route + path, { method, body: data === undefined ? undefined : JSON.stringify(data),
    headers: { 'Content-Type': 'application/json' } });
  const body = await response.json();
  network.push({ from: 'http', path, method, request: data, status: response.status, response: body });
  assert.equal(response.status, status, JSON.stringify(body));
  return body;
}
function observe(page) {
  page.on('pageerror', (error) => pageErrors.push(String(error)));
  page.on('response', (response) => {
    const path = new URL(response.url()).pathname;
    if (!path.startsWith(route)) return;
    const row = { from: 'browser', path: path.slice(route.length), method: response.request().method(),
      status: response.status(), request: response.request().postDataJSON() };
    network.push(row);
    const read = response.json().then((body) => { row.response = body; }).catch(() => { row.response_unreadable = true; });
    pendingResponses.add(read);
    void read.finally(() => pendingResponses.delete(read));
  });
}
async function event(page, path, action, status = 200, method = 'POST') {
  const response = page.waitForResponse((row) => new URL(row.url()).pathname === route + path && row.request().method() === method);
  await action();
  const reply = await response;
  const body = await reply.json();
  assert.equal(reply.status(), status, JSON.stringify(body));
  return body;
}
async function capture(page, viewport, name, selector = 'main') {
  const folder = join(output, viewport);
  await mkdir(folder, { recursive: true });
  const dom = await page.evaluate((selector) => {
    const area = document.querySelector(selector);
    const main = document.querySelector('main');
    const active = document.activeElement;
    return {
      width: innerWidth, height: innerHeight, documentWidth: document.documentElement.scrollWidth,
      mainWidth: main?.clientWidth, mainScroll: main?.scrollWidth,
      areaWidth: area?.clientWidth, areaScroll: area?.scrollWidth,
      topbars: document.querySelectorAll('.topbar').length,
      breadcrumb: document.querySelector('.crumbbar')?.innerText,
      compareX: document.querySelector('.impact-compare')?.getBoundingClientRect().left,
      compareFirstX: document.querySelector('.impact-compare label')?.getBoundingClientRect().left,
      openDetails: [...(area?.querySelectorAll('details[open]') ?? [])].map((node) => node.querySelector('summary')?.innerText),
      focus: active?.textContent?.trim().slice(0, 70),
      text: (area ?? document.body).innerText,
    };
  }, selector);
  assert.equal(dom.documentWidth, dom.width, name);
  if (!name.startsWith('reference')) {
    assert.equal(dom.topbars, 1, name);
    assert.equal(dom.mainWidth, dom.mainScroll, name);
    assert(!dom.text.includes('原型测试视角切换'), name);
  }
  await page.screenshot({ path: join(folder, name + '.png'), animations: 'disabled' });
  await writeFile(join(folder, name + '.dom.json'), JSON.stringify(dom, null, 2) + '\n');
  return dom;
}
function pointPayload(source, point, overrides = {}) {
  return { expected_revision: 0, settings: {
    deployment_digest: source.deployment_digest, policy_digest: source.policy_digest,
    project: 'controlled-stage-e', point, schedule: 'UTC 00:00–24:00',
    alert_level: 'medium', desired_unknown_policy: 'manual_review', ...overrides,
  } };
}
function scope(row) {
  const { deployment_digest, project, point } = row;
  return { deployment_digest, project, point };
}
function installKey(row) {
  return JSON.stringify([row.trace.binding.attempt_digest, row.policy?.policy_digest]);
}
async function chooseDeployment(page, receipt) {
  const select = page.getByLabel('绑定回执');
  await select.locator('option').nth(1).waitFor({ state: 'attached' });
  await select.selectOption(installKey(receipt));
}
async function pair(page, kind, before, after) {
  const label = { question: '观察问题 · N04', subject: '观察主体 · N03', rule: '巡检算法 · Rule', scenario: '场景发布包 · Scenario' }[kind];
  await button(page.getByRole('group', { name: '比较资产类型' }), label).click();
  await page.getByLabel('对比对象').selectOption(before.asset_id);
  await page.getByLabel('基准版本').selectOption(key(before));
  return event(page, 'inspection/impact', () => page.getByLabel('目标版本').selectOption(key(after)));
}

try {
  await restart('fastapi-unconfigured', { JIMU_EXECUTION_INDEX: '' });
  launch('node', ['node_modules/vite/bin/vite.js', '--config', '../artifacts/v3_2_stage_e/vite.config.mjs'],
    { ...env, JIMU_STAGE_E_WEB_PORT: String(webPort), JIMU_STAGE_E_API: backend }, 'vite', 'frontend');
  launch(python, ['-m', 'http.server', String(prototypePort), '--bind', '127.0.0.1', '--directory', 'docs/ui'], env, 'prototype');
  await ready(web + route + 'inspection/versions');
  await ready(prototype);
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  observe(page);
  const fallbackReport = await api('evaluation-reports', { selection: locks.mask, metrics: [cleanDraft.precision] }, 201);
  await page.goto(web);
  await heading(page, '巡检项全景清单').waitFor();
  await button(page, '算法工作台').click();
  await button(page, /^手动创建/).first().click();
  await page.getByLabel('规则名称').fill('阶段 E 佩戴规则');
  await page.getByLabel('新算法标识').fill('stage_e_mask');
  await page.getByLabel('违规语义').fill('当口罩缺失时检查佩戴违规，信息不完整时保留 unknown。');
  const subject = page.getByRole('combobox', { name: /^观察主体/ });
  const question = page.getByRole('combobox', { name: /^观察问项/ });
  await subject.selectOption(await subject.getByRole('option', { name: /person@1/ }).getAttribute('value'));
  await question.selectOption(await question.getByRole('option', { name: /person_mask_observation@1/ }).getAttribute('value'));
  await page.getByLabel('触发字段').selectOption('mask_absent');
  const checked = await event(page, 'rules/drafts/check', () => button(page, '继续配置判定').click());
  assert.deepEqual(checked.errors, []);
  const draft = await event(page, 'rules/drafts/save', () => button(page, '保存巡检项草稿').click());
  assert.deepEqual(exact(draft), checked.rule_ref);
  await button(page, '以此版本创建修订').waitFor();
  await page.reload();
  await heading(page, '阶段 E 佩戴规则').waitFor();
  await capture(page, 'flow', '01-draft-readback');

  const publishedRule = control('derive-rule', JSON.stringify(draft));
  const selection = (rule) => ({ ...locks.mask, target_ref: exact(rule) });
  const beforeReport = await api('evaluation-reports', { selection: selection(draft), metrics: [cleanDraft.precision] }, 201);
  const afterReport = await api('evaluation-reports', { selection: selection(publishedRule), metrics: [cleanDraft.precision] }, 201);
  const ruleReportLink = new URLSearchParams({
    id: publishedRule.rule_id, version: publishedRule.version, hash: publishedRule.content_hash,
    report_id: afterReport.ref.asset_id, report_version: afterReport.ref.version, report_hash: afterReport.ref.content_hash,
    kind: 'rule',
  });
  await page.goto(web + '/evaluations?' + ruleReportLink);
  await heading(page, '本次门禁快照').waitFor();
  await capture(page, 'flow', '02-exact-report');

  await button(page, '场景与发布').click();
  await button(page, '新建巡检场景').click();
  const dialog = page.getByRole('dialog', { name: '新建巡检场景' });
  await dialog.locator('[name="scenario_id"]').fill('stage-e-managed');
  await dialog.locator('[name="device_id"]').fill('stage-e-camera');
  const sceneDraft = await event(page, 'scenes/drafts', () => button(dialog, '创建场景').click(), 201);
  assert.equal(sceneDraft.device_id, 'stage-e-camera');
  await page.getByLabel('策略与提示词来源').selectOption(key(locks.mask_release));
  await button(page, '添加已发布算法').click();
  const picker = page.getByRole('dialog', { name: '添加已发布算法' });
  await picker.getByRole('searchbox').fill('stage_e_mask');
  await picker.getByRole('checkbox', { name: /阶段 E 佩戴规则/ }).check();
  await button(picker, '确认添加').click();
  const candidate = await event(page, 'scenes/candidate', () => button(page, '查看清单').click());
  const beforeRejection = await hashes();
  const gate = await event(page, 'scenes/gate', () => button(page, '执行双门禁校验').click());
  assert.equal(gate.ready, false);
  const rejected = await api('scenes/publish', { snapshot_json: candidate.snapshot_json }, 409);
  assert.equal(rejected.detail.kind, 'gate_rejected');
  assert.deepEqual(await hashes(), beforeRejection);
  await page.getByRole('group', { name: '签发使用的精确评测报告' }).getByRole('combobox').selectOption(key(afterReport.ref));
  const accepted = await event(page, 'scenes/gate', () => button(page, '重新核证').click());
  assert.equal(accepted.ready, true);
  await button(page, '前往锁定发布快照').click();
  const signed = await event(page, 'scenes/publish', () => button(page, '确认锁定发布').click());
  assert.deepEqual(signed.device_association, { release_ref: signed.ref, device_id: sceneDraft.device_id });
  assert.deepEqual(signed.evaluation_lock.selections, [{ rule_ref: exact(publishedRule), report_ref: afterReport.ref }]);
  const bundle = (await event(page, 'scenes/compile', () => button(page, '提交编译出包').click())).bundle;
  await heading(page, 'CompiledBundle · M3.1/2').waitFor();
  assert.equal(await page.locator('.scene-node[open]').count(), 0);
  await capture(page, 'flow', '03-signed-compiled');
  const install = approvals(signed.ref, bundle);
  const zeroWrite = await hashes();
  await writeFile(env.JIMU_SCENE_ENGINEERING, JSON.stringify({ ...engineering, graph_settings: {
    ...engineering.graph_settings, execution_config: { ...engineering.graph_settings.execution_config, timeout_ms: engineering.graph_settings.execution_config.timeout_ms + 1 },
  } }));
  assert.equal((await api('operations/bind', install, 409)).detail, 'engineering_changed_recompile_selected_release');
  assert.deepEqual(await hashes(), zeroWrite);
  await writeFile(env.JIMU_SCENE_ENGINEERING, JSON.stringify(engineering));
  control('fault');
  await button(page, '部署与策略').click();
  await page.getByLabel('发布场景').selectOption(key(signed.ref));
  const failedPolicy = await event(page, 'operations/bind', () => button(page, '批准并绑定部署').click());
  assert.equal(failedPolicy.policy_status, 'registration_failed');
  assert.equal(failedPolicy.policy, null);
  assert(failedPolicy.trace.binding.outcome.deployment_digest);
  control('recover');
  const recover = await event(page, 'operations/policy', () => button(page, '补登记处置策略').click(), 200, 'PUT');
  assert.equal(recover.policy_status, 'registered');
  const afterRecovery = await hashes();
  const repeated = await api('operations/bind', install);
  assert.equal(repeated.trace.binding.attempt_digest, recover.trace.binding.attempt_digest);
  assert.equal(repeated.policy.policy_digest, recover.policy.policy_digest);
  assert.deepEqual(await hashes(), afterRecovery);
  await page.getByLabel('项目 / 区域').fill('controlled-stage-e');
  await page.getByLabel('点位标识').fill('CAM-A');
  await page.getByLabel('生效时段（含时区）').fill('UTC 00:00–24:00');
  const point = await event(page, 'operations/point', () => button(page, '保存点位配置').click(), 200, 'PUT');
  await page.getByText(/已保存并回读配置/).waitFor();
  assert.equal(point.revision, 1);
  const priorCas = await hashes();
  const pointSettings = { ...point };
  delete pointSettings.revision;
  assert.equal((await api('operations/point', { settings: pointSettings, expected_revision: 0 }, 409, 'PUT')).detail, 'point_settings_revision_conflict');
  assert.deepEqual(await hashes(), priorCas);
  await page.getByText('现场回流未接入', { exact: true }).waitFor();
  assert.equal(await page.locator('.inspection-runtime-kpis').count(), 0);
  await capture(page, 'flow', '04-policy-cas-unconnected');
  summary.proofs.operations = { draft: exact(draft), checked, publishedRule: exact(publishedRule), reports: [beforeReport.ref, afterReport.ref],
    sceneDraft, signed: signed.ref, bundle: bundle.bundle_hash, beforeRejection, zeroWrite, afterRecovery, priorCas,
    recovery: recover.trace.binding.attempt_digest, policy: recover.policy.policy_digest, point };

  const catalog = await api('capabilities');
  const oldQuestion = catalog.find((item) => item.question_id === locks.question.target_ref.asset_id && item.version === '1');
  const oldSubject = catalog.find((item) => item.subject_id === 'person' && item.version === '1');
  const derive = (expected, version) => api('capabilities/change', { expected, action: 'derive', version });
  const save = (expected, fields) => api('capabilities/change', { expected, action: 'save', fields });
  const newQuestion = await save(await derive(oldQuestion, 'stage-e'), {
    output_fields: oldQuestion.output_fields.map((field) => field.field_key === 'mask_absent'
      ? { ...field, data_type: { kind: 'string' }, description: '阶段 E 对照，佩戴状态以文本复核。' } : field),
    structured_prompt: { ...oldQuestion.structured_prompt, task: '逐个复核人员。\n遮挡时保留不确定。' },
  });
  const subjectA = await save(await derive(oldSubject, 'stage-e-a'), { grounding_terms: ['人', '行人', '人员'] });
  const subjectB = await save(await derive(oldSubject, 'stage-e-b'), { grounding_terms: ['行人', '人', '值守人员'] });
  const second = await api('scenes/candidate', {
    scenario_id: signed.ref.asset_id, version: '2', name: '阶段 E 对照场景', base_ref: locks.mask_release,
    categories: locks.mask_categories, active_category_ids: locks.mask_active,
  });
  const signedSecond = await api('scenes/publish', { snapshot_json: second.snapshot_json,
    evaluation_reports: [{ rule_ref: locks.mask.target_ref, report_ref: fallbackReport.ref }] });
  const objectsPoint = await api('operations/point', pointPayload(runtime.objects, 'same-point'), 200, 'PUT');
  const objectsZero = await api('operations/point', pointPayload(runtime.objects, 'quiet'), 200, 'PUT');
  const legacyPoint = await api('operations/point', pointPayload(runtime.legacy, 'same-point'), 200, 'PUT');
  const legacyEmpty = await api('operations/point', pointPayload(runtime.legacy, 'other-quiet'), 200, 'PUT');
  const scopes = [objectsPoint, objectsZero, legacyPoint, legacyEmpty, point].map(scope);
  const now = Date.now();
  const cover = scopes.map((row) => ({ ...row, start: new Date(now - 8 * 86400000).toISOString(), end: new Date(now + 86400000).toISOString() }));
  const index = { source: 'stage-e-readonly-index', origin: 'controlled', coverage: cover,
    events: [objectsPoint, legacyPoint].flatMap((row, i) => ['evaluated', 'clean'].map((flavor, offset) => ({
      ...scope(row), execution_id: `stage-e-${i ? 'legacy' : 'objects'}-${flavor}`, occurred_at: new Date(now - 3600000 + offset).toISOString(),
    }))) };
  const putIndex = (value) => writeFile(env.JIMU_EXECUTION_INDEX, JSON.stringify(value, null, 2) + '\n');
  await putIndex(index);
  await restart('fastapi-no-archive', { JIMU_EXECUTION_ARCHIVE: '' });
  assert.equal((await api('operations/feedback', { deployment_digest: point.deployment_digest })).totals, null);
  await page.reload();
  await page.getByText('现场回流未接入', { exact: true }).waitFor();
  assert.equal(await page.locator('.inspection-runtime-kpis').count(), 0);
  await restart('fastapi-configured');
  const ops = await api('operations');
  const stored = (source) => ops.attempts.find((row) => row.trace.binding.attempt_digest === source.attempt_digest && row.policy?.policy_digest === source.policy_digest);
  const objectInstall = stored(runtime.objects);
  const legacyInstall = stored(runtime.legacy);
  const justObject = { deployment_digest: runtime.objects.deployment_digest };
  const justLegacy = { deployment_digest: runtime.legacy.deployment_digest };
  const mixed = { ...justObject, additional_deployments: [runtime.legacy.deployment_digest] };
  const feedback = await api('operations/feedback', mixed);
  const objectScore = runtime.objects.executions.evaluated.sealed_plan_rule_evaluations;
  const legacyScore = runtime.legacy.executions.evaluated.sealed_plan_rule_evaluations;
  const legacyJev = runtime.legacy.executions.evaluated.comparison_verdicts.filter((verdict) => verdict === 'VIOLATION').length;
  assert(feedback.totals.complete);
  assert.equal(feedback.totals.rule_evaluations, objectScore + legacyScore);
  assert.equal(feedback.totals.jev_violation_targets, null);
  assert.equal(feedback.totals.verified_executions, 4);
  assert.equal(feedback.points.filter((row) => row.status === 'zero').length, 2);
  const objectOnly = await api('operations/feedback', justObject);
  const legacyOnly = await api('operations/feedback', justLegacy);
  const zeroOnly = await api('operations/feedback', { deployment_digest: point.deployment_digest });
  assert.deepEqual(zeroOnly.totals, { complete: true, verified_executions: 0, rule_evaluations: 0, ast_unknown: 0, jev_violation_targets: 0 });
  for (const [portion, name, normalCount, violationCount, protocol] of [
    [objectOnly, 'objects', objectScore, null, 'object_rule_matching'],
    [legacyOnly, 'legacy', legacyScore, legacyJev, 'legacy_jev'],
  ]) {
    const rows = portion.points.flatMap((p) => p.records);
    assert.deepEqual(rows.map((row) => [row.execution_id, row.protocol, row.rule_evaluations, row.jev_violation_targets]), [
      [`stage-e-${name}-evaluated`, protocol, normalCount, violationCount],
      [`stage-e-${name}-clean`, protocol, 0, 0],
    ]);
  }
  summary.proofs.boundary = control('window-boundary', JSON.stringify(justObject));
  await page.reload();
  await chooseDeployment(page, objectInstall);
  await page.getByText('受控只读索引（工程验证）', { exact: false }).waitFor();
  const feedbackPanel = page.locator('.runtime-feedback');
  const setMetrics = async (expectedRules, expectedJev) => {
    await feedbackPanel.locator('.inspection-runtime-kpis strong').nth(1).waitFor();
    const totals = await feedbackPanel.locator('.inspection-runtime-kpis strong').allTextContents();
    assert.equal(totals[1], String(expectedRules));
    assert.equal(totals[2], String(expectedJev));
  };
  await setMetrics(objectScore, '—');
  await chooseDeployment(page, ops.attempts.find((row) => row.trace.binding.attempt_digest === recover.trace.binding.attempt_digest && row.policy));
  await setMetrics(0, 0);
  await feedbackPanel.getByText(/完整覆盖窗口内没有事件/).waitFor();
  await capture(page, 'flow', '05a-zero-window');
  await chooseDeployment(page, objectInstall);
  await setMetrics(objectScore, '—');
  await feedbackPanel.locator('summary').filter({ hasText: 'same-point' }).click();
  await feedbackPanel.getByText('stage-e-objects-evaluated', { exact: true }).waitFor();
  await feedbackPanel.getByText('stage-e-objects-clean', { exact: true }).waitFor();
  await capture(page, 'flow', '05-object-and-clean');
  await event(page, 'operations/feedback', () => page.getByLabel('合并查看另一精确部署').selectOption(runtime.legacy.deployment_digest));
  await setMetrics(objectScore + legacyScore, '—');
  await capture(page, 'flow', '06-mixed');
  const feedbackDelay = [];
  let releaseDelayed;
  let upstreamReceived;
  const upstream = new Promise((resolve) => { upstreamReceived = resolve; });
  const delay = new Promise((resolve) => { releaseDelayed = resolve; });
  await page.route('**/operations/feedback', async (intercepted) => {
    if (intercepted.request().postDataJSON().deployment_digest !== runtime.objects.deployment_digest) return intercepted.continue();
    const response = await intercepted.fetch();
    feedbackDelay.push(response.status());
    upstreamReceived();
    await delay;
    await intercepted.fulfill({ response }).catch(() => {});
  });
  await chooseDeployment(page, legacyInstall);
  await setMetrics(legacyScore, legacyJev);
  const staleRequest = page.waitForRequest((request) => request.url().endsWith('/operations/feedback') && request.postDataJSON().deployment_digest === runtime.objects.deployment_digest);
  await chooseDeployment(page, objectInstall);
  await staleRequest;
  await upstream;
  await chooseDeployment(page, legacyInstall);
  await setMetrics(legacyScore, legacyJev);
  releaseDelayed();
  await page.unrouteAll({ behavior: 'wait' });
  await setMetrics(legacyScore, legacyJev);
  assert.equal(await feedbackPanel.getByText('stage-e-objects-evaluated', { exact: true }).count(), 0);
  await feedbackPanel.locator('summary').filter({ hasText: 'same-point' }).click();
  await feedbackPanel.getByText('stage-e-legacy-clean', { exact: true }).waitFor();
  await capture(page, 'flow', '07-legacy-after-delayed-object');

  const partial = { ...index, coverage: cover.filter((row) => row.point !== 'quiet'), events: [...index.events,
    { ...scope(objectsPoint), execution_id: 'missing-controlled-archive', occurred_at: new Date(now - 1800000).toISOString() }] };
  await putIndex(partial);
  const incomplete = await api('operations/feedback', justObject);
  assert.equal(incomplete.totals.rule_evaluations, null);
  assert.deepEqual(incomplete.points.map((row) => row.status), ['coverage_missing', 'partial']);
  await chooseDeployment(page, objectInstall);
  await feedbackPanel.getByText(/缺少完整窗口覆盖证明/).waitFor();
  await feedbackPanel.locator('summary').filter({ hasText: 'same-point' }).click();
  await feedbackPanel.getByText(/归档不可核验.*missing-controlled-archive/).waitFor();
  await capture(page, 'flow', '08-partial-and-unverified');
  await writeFile(env.JIMU_EXECUTION_INDEX, '{"source":"duplicate","source":"duplicate"}');
  await api('operations/feedback', justObject, 503);
  await chooseDeployment(page, legacyInstall);
  await feedbackPanel.getByRole('alert').filter({ hasText: '回流索引不可用' }).waitFor();
  await capture(page, 'flow', '09-corrupt-index');
  await putIndex(index);
  await button(feedbackPanel, '重试回流核对').click();
  await setMetrics(legacyScore, legacyJev);
  const immutable = await hashes();

  await button(page, '版本与影响').click();
  await page.getByLabel('对比对象').locator('option').nth(1).waitFor({ state: 'attached' });
  assert.deepEqual(await Promise.all(['对比对象', '基准版本', '目标版本'].map((name) => page.getByLabel(name).inputValue())), ['', '', '']);
  assert.equal(network.filter((row) => row.path === 'inspection/impact').length, 0);
  await capture(page, 'flow', '10-impact-empty');
  await page.getByRole('searchbox', { name: '搜索对象' }).fill(' missing-asset ');
  await page.getByText('没有匹配的对象。').waitFor();
  await page.getByRole('searchbox', { name: '搜索对象' }).fill(' ' + oldQuestion.question_id.toUpperCase() + ' ');
  const questionDiff = await pair(page, 'question', exact(oldQuestion), exact(newQuestion));
  assert(questionDiff.diff.switch_blocked);
  assert(questionDiff.fields.some((field) => field.field_key === 'mask_absent' && field.before.data_type.kind === 'boolean' && field.after.data_type.kind === 'string'));
  assert(questionDiff.points.some((row) => row.revision === 'before' && row.point.point === point.point));
  assert(!questionDiff.points.some((row) => row.revision === 'after'));
  await heading(page, '字段契约差异').waitFor();
  await page.getByText('查看模型片段行级 Diff').click();
  await capture(page, 'flow', '11-question');
  await link(page, '查看基准版详情').click();
  assert.equal(new URL(page.url()).searchParams.get('hash'), oldQuestion.content_hash);
  await button(page, '返回版本与影响').click();
  await heading(page, '字段契约差异').waitFor();
  const swapped = await event(page, 'inspection/impact', () => button(page, '互换').click());
  assert.deepEqual(swapped.diff.before, exact(newQuestion));
  assert.equal(swapped.diff.switch_blocked, false);
  assert(swapped.points.some((row) => row.revision === 'after'));
  await heading(page, '字段契约差异').waitFor();
  const subjectDiff = await pair(page, 'subject', exact(subjectA), exact(subjectB));
  assert.equal(subjectDiff.subject_diff.before.source, 'declaration');
  assert.deepEqual(new Set(subjectDiff.subject_diff.terms.map((row) => row.change)), new Set(['added', 'removed', 'moved']));
  await heading(page, '有序词条变化').waitFor();
  await capture(page, 'flow', '12-subject');
  const ruleDiff = await pair(page, 'rule', exact(draft), exact(publishedRule));
  assert(ruleDiff.rule_diff.ast_changes.some((row) => row.after?.operator === 'not'));
  assert.deepEqual(ruleDiff.rule_diff.evaluations.pairs.map((row) => [row.before.report_ref, row.after.report_ref]), [[beforeReport.ref, afterReport.ref]]);
  await heading(page, '判定 AST 节点差异').waitFor();
  await capture(page, 'flow', '13-rule');
  const scenarioDiff = await pair(page, 'scenario', signed.ref, signedSecond.ref);
  assert.equal(scenarioDiff.scenario_diff.before.device.device_id, sceneDraft.device_id);
  assert.equal(scenarioDiff.scenario_diff.after.device, null);
  assert.deepEqual(scenarioDiff.scenario_diff.after.bundles, []);
  await page.getByText('至少一侧无精确编译产物，无法比较联合载荷。').waitFor();
  assert.deepEqual(await hashes(), immutable);
  const secondBundle = (await api('scenes/compile', { ref: signedSecond.ref })).bundle;
  await button(page, '清空').click();
  await pair(page, 'scenario', signed.ref, signedSecond.ref);
  await page.getByLabel('基准 Bundle').selectOption(bundle.bundle_hash);
  await page.getByLabel('目标 Bundle').selectOption(secondBundle.bundle_hash);
  const previous = network.filter((row) => row.path === 'scenes/compiled-preview').length;
  await page.getByText('查看两侧 N04 载荷').click();
  await page.getByText(/联合载荷文字/).waitFor();
  assert.equal(network.filter((row) => row.path === 'scenes/compiled-preview').length, previous + 2);
  await capture(page, 'flow', '14-scenario');
  await api('inspection/impact', { asset_type: 'scenario', before: signed.ref, after: signed.ref }, 422);
  await api('inspection/impact', { asset_type: 'scenario', before: signed.ref, after: locks.mask_release }, 422);
  await api('inspection/impact', { asset_type: 'scenario', before: signed.ref, after: { ...signedSecond.ref, content_hash: signed.ref.content_hash } }, 422);
  await api('scenes/compiled-preview', { release_ref: signed.ref, bundle_digest: secondBundle.bundle_hash }, 404);

  const beforeRestart = await hashes();
  await restart('fastapi-restart-readback');
  assert.deepEqual(await hashes(), beforeRestart);
  assert.deepEqual((await api('scenes/read', { ref: signed.ref })).device_association, signed.device_association);
  assert.deepEqual((await api('operations')).points.find((row) => row.point === 'CAM-A'), point);
  const currentMixed = await api('operations/feedback', mixed);
  assert.deepEqual(currentMixed.totals, feedback.totals);
  summary.proofs.runtime = { runtime, pointScopes: scopes, mixed: feedback, zeroOnly, incomplete, feedbackDelay, beforeRestart };
  await writeFile(join(output, 'index.json'), await readFile(env.JIMU_EXECUTION_INDEX));
  await store('runtime-sources.json', runtime);
  await page.close();

  for (const [width, height] of [[1280, 800], [1440, 900], [1920, 1080]]) {
    const size = `${width}x${height}`;
    const context = await browser.newContext({ viewport: { width, height } });
    const page = await context.newPage();
    observe(page);
    for (const [path, label, readyText] of [
      ['/', '01-overview', '巡检项全景清单'], ['/algorithms', '02-algorithms', '待装配清单'],
      ['/capabilities', '03-capabilities', null], ['/evaluations', '04-evaluations', null], ['/scenes', '05-scenes', null],
    ]) {
      await page.goto(web + path);
      if (readyText) await page.getByText(readyText, { exact: true }).first().waitFor();
      else await page.waitForLoadState('networkidle');
      await capture(page, size, label);
    }
    await page.goto(web + '/deployment');
    await chooseDeployment(page, objectInstall);
    await page.getByText('受控只读索引（工程验证）', { exact: false }).waitFor();
    await capture(page, size, '06-deployment');
    await page.goto(web + '/impact');
    await page.getByLabel('对比对象').locator('option').nth(1).waitFor({ state: 'attached' });
    const empty = await capture(page, size, '07-impact-empty');
    assert(empty.compareFirstX - empty.compareX <= 20);
    await pair(page, 'question', exact(oldQuestion), exact(newQuestion));
    await heading(page, '字段契约差异').waitFor();
    await capture(page, size, '08-impact-question');

    const reference = await context.newPage();
    await reference.route('https://cdn.tailwindcss.com/3.4.17', (row) => row.fulfill({ contentType: 'application/javascript', body: tailwind }));
    await reference.goto(prototype);
    await reference.locator('[data-nav="deploy"]:visible').first().click();
    await capture(reference, size, 'reference-deployment');
    await reference.locator('[data-nav="impact"]:visible').first().click();
    await capture(reference, size, 'reference-impact');
    summary.viewports[size] = { modules: 7, prototype: ['部署与策略', '版本与影响'], productCompareIndent: empty.compareFirstX - empty.compareX };
    await context.close();
  }
  const mobile = await browser.newPage({ viewport: { width: 700, height: 800 } });
  observe(mobile);
  await mobile.goto(web + '/impact');
  const drawerButton = button(mobile, '主导航');
  await drawerButton.click();
  const drawer = mobile.getByRole('dialog', { name: '工作台导航' });
  await drawer.waitFor();
  await mobile.keyboard.press('Escape');
  await drawer.waitFor({ state: 'hidden' });
  assert.equal(await drawerButton.evaluate((node) => node === document.activeElement), true);
  await capture(mobile, '700x800', 'impact-narrow');
  await mobile.close();
  assert.deepEqual(pageErrors, []);
  assert.equal(await readState('bind-dispatch.txt'), null);
  summary.finished = new Date().toISOString();
} finally {
  await Promise.allSettled([...pendingResponses]);
  await browser.close();
  await Promise.all([...processes].map(stop));
  await store('summary.json', summary);
  await writeFile(join(output, 'http.json.gz'), gzipSync(JSON.stringify(network, null, 2) + '\n'));
}
