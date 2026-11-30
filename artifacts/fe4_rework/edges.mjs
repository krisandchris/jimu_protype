import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { once } from 'node:events';
import { createWriteStream } from 'node:fs';
import { mkdir, mkdtemp, readFile, rename, rmdir, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = fileURLToPath(new URL('.', import.meta.url));
const root = resolve(here, '../..');
const out = resolve(process.env.FE4_EDGE_OUT || join(here, 'edges'));
const python = process.env.JIMU_PYTHON || join(root, '.venv/bin/python');
const frontend = join(root, 'frontend');
const load = createRequire(join(frontend, 'package.json'));
const playwright = process.env.FE4_PLAYWRIGHT || execFileSync('which', ['playwright'], { encoding: 'utf8' }).trim();
const { chromium } = createRequire(playwright)('playwright');
const { createServer: vite } = await import(pathToFileURL(load.resolve('vite')));
const { default: tailwindConfig } = await import(pathToFileURL(join(frontend, 'tailwind.config.js')));
const work = await mkdtemp(join(tmpdir(), 'jimu-fe4-rework-'));
const git = (...args) => execFileSync('git', args, { cwd: root, encoding: 'utf8' }).trim();
const sha = git('rev-parse', 'HEAD');
assert.equal(sha, process.env.FE4_PRODUCT);
assert.equal(git('diff', '--name-only', 'HEAD', '--', 'src', 'frontend', 'docs', 'tests'), '');
const record = (file, body) => writeFile(file, JSON.stringify(body, null, 2) + '\n');
const operation = '/api/v1/operations';
const statePath = (path, name) => join(path, name + '.sqlite');

async function freePort() {
  const socket = createServer();
  await new Promise((done) => socket.listen(0, '127.0.0.1', done));
  const number = socket.address().port;
  await new Promise((done) => socket.close(done));
  return number;
}

function sql(db, command) {
  return JSON.parse(execFileSync(python, ['-c',
    'import sqlite3,sys,json; db=sqlite3.connect(sys.argv[1]); rows=db.execute(sys.argv[2]).fetchall(); db.commit(); print(json.dumps(rows,default=lambda v:v.hex()))',
    db, command], { cwd: root, encoding: 'utf8' }));
}

function persisted(path) {
  return {
    bindings: sql(statePath(path, 'deployment'), 'SELECT * FROM binding_attempts ORDER BY digest'),
    points: sql(statePath(path, 'operations'), 'SELECT * FROM point_settings ORDER BY deployment,project,point'),
  };
}

async function capture(page, folder, name, viewport, anchor) {
  if (anchor) await anchor.evaluate((node) => node.scrollIntoView({ block: 'center' }));
  else await page.evaluate(() => window.scrollTo(0, 0));
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: join(folder, `${name}.png`), animations: 'disabled' });
  await writeFile(join(folder, `${name}.html`), await page.content());
  const dimensions = await page.evaluate(() => ({ width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth }));
  assert.deepEqual(dimensions, { ...viewport, scrollWidth: viewport.width });
  await record(join(folder, `${name}.json`), dimensions);
}

async function request(url, path, body, method = body ? 'POST' : 'GET') {
  const reply = await fetch(url + path, { method, ...(body ? { body: JSON.stringify(body), headers: { 'content-type': 'application/json' } } : {}) });
  return { status: reply.status, body: await reply.json() };
}

async function action(page, endpoint, method, invoke) {
  const next = page.waitForResponse((reply) => new URL(reply.url()).pathname === operation + endpoint && reply.request().method() === method);
  await invoke();
  const reply = await next;
  return { status: reply.status(), request: reply.request().postDataJSON(), body: await reply.json() };
}

async function edges(browser, viewport) {
  const folder = join(out, `${viewport.width}x${viewport.height}`);
  const state = join(work, String(viewport.width));
  await mkdir(folder, { recursive: true });
  await mkdir(state, { recursive: true });
  const port = await freePort();
  const backend = `http://127.0.0.1:${port}`;
  const log = createWriteStream(join(folder, 'fastapi.log'));
  const api = spawn(python, [join(here, 'serve.py')], { cwd: root, env: {
    ...process.env, PYTHONPATH: `${join(root, 'src')}:${root}`, JIMU_ASSET_DB: statePath(state, 'library'),
    JIMU_DEV_PORT: String(port), FE4_CONTROLLED_FEEDBACK: '1', FE3_R3_SEED: '0',
  } });
  api.stdout.pipe(log, { end: false });
  api.stderr.pipe(log, { end: false });
  let app, page;
  const proof = {}, network = [], pageErrors = [], consoleErrors = [];
  try {
    let ready = false;
    for (let i = 0; i < 200 && api.exitCode === null; i++) {
      try { if ((await fetch(backend + '/openapi.json')).ok) { ready = true; break; } } catch { /* Startup. */ }
      await new Promise((done) => setTimeout(done, 150));
    }
    assert.ok(ready, 'public workbench host did not start');
    app = await vite({ root: frontend, cacheDir: join(work, 'vite'), server: {
      host: '127.0.0.1', port: await freePort(), strictPort: true, proxy: { '/api': backend },
    }, css: { postcss: { plugins: [
      load('tailwindcss')({ ...tailwindConfig, content: tailwindConfig.content.map((item) => join(frontend, item)) }),
      load('autoprefixer')(),
    ] } } });
    await app.listen();
    page = await browser.newPage({ viewport });
    page.on('pageerror', (error) => pageErrors.push(String(error)));
    page.on('console', (message) => { if (message.type() === 'error') consoleErrors.push(message.text()); });
    page.on('response', (reply) => {
      const path = new URL(reply.url()).pathname;
      if (path.startsWith('/api/')) network.push((async () => ({ path, method: reply.request().method(), status: reply.status(),
        request: reply.request().postDataJSON(), body: await reply.text().catch(String) }))());
    });
    await page.goto(app.resolvedUrls.local[0]);
    const button = (name) => page.getByRole('button', { name, exact: true });
    const input = (name) => page.getByLabel(name).and(page.locator('input, select'));
    await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '部署与策略', exact: true }).click();
    const bindSelect = input('绑定回执');
    const openControlled = () => action(page, '/feedback', 'POST', () => bindSelect.selectOption({ index: 1 }));
    proof.valid = await openControlled();
    assert.equal(proof.valid.status, 200);
    assert.equal(proof.valid.body.origin, 'controlled');
    assert.deepEqual(proof.valid.body.points.map((row) => row.status), ['verified', 'zero', 'coverage_missing']);
    const original = await readFile(join(state, 'index.json'), 'utf8');
    const archive = JSON.parse(await readFile(join(state, 'archive-readback.json'), 'utf8'));
    const actual = proof.valid.body.points[0].records[0];
    assert.equal(actual.execution_id, archive.admission.task.execution_id);
    assert.equal(proof.valid.body.points[0].deployment_digest, archive.admission.task.deployment_digest);
    assert.equal(actual.rule_evaluations, archive.result.rule_evaluation_count);
    await record(join(folder, 'controlled-archive-readback.json'), archive);
    await writeFile(join(folder, 'controlled-index.json'), original);
    await page.getByText(/A 有档案 · 完整覆盖/).waitFor();
    await capture(page, folder, 'R1-valid-and-zero', viewport);

    const eventPart = original.indexOf('"events"');
    const duplicate = original.slice(0, eventPart) + original.slice(eventPart)
      .replace('"point": "A 有档案"', '"point": "A 有档案", "point": "B 完整覆盖零事件"');
    assert.notEqual(duplicate, original);
    await writeFile(join(state, 'index.json'), duplicate);
    await writeFile(join(folder, 'R1-duplicate-input.json'), duplicate);
    await bindSelect.selectOption({ index: 0 });
    proof.duplicate = await openControlled();
    assert.deepEqual([proof.duplicate.status, proof.duplicate.body], [503, { detail: 'execution_index_duplicate_json_members' }]);
    await page.getByText(/回流索引不可用 · 存在重复 JSON 成员/).waitFor();
    assert.equal(await page.locator('.inspection-runtime-kpis, .inspection-feedback-point').count(), 0);
    await capture(page, folder, 'R1-duplicate-unavailable', viewport);
    await writeFile(join(state, 'index.json'), original);
    await bindSelect.selectOption({ index: 0 });
    proof.validAgain = await openControlled();
    assert.deepEqual(proof.validAgain.body.points, proof.valid.body.points);

    const scenes = await request(backend, '/api/v1/scenes');
    const ref = scenes.body.find((item) => item.ref.asset_id === 'synthetic_person_mask_visual').ref;
    proof.compile = await request(backend, '/api/v1/scenes/compile', { ref });
    assert.equal(proof.compile.body.compile_status, 'succeeded');
    await bindSelect.selectOption({ index: 0 });
    await input('发布场景').selectOption(JSON.stringify([ref.asset_id, ref.version, ref.content_hash]));
    await input('登记 Unknown 处置').selectOption('recapture');
    const policy = statePath(state, 'policy');
    proof.before = persisted(state);
    await rename(policy, policy + '.good');
    await mkdir(policy);
    proof.preflight = await action(page, '/bind', 'POST', () => button('批准并绑定部署').click());
    assert.deepEqual([proof.preflight.status, proof.preflight.body], [503, { detail: 'policy_store_preflight_failed' }]);
    assert.deepEqual(persisted(state), proof.before);
    await page.getByText(/处置策略库不可用，绑定未启动/).waitFor();
    await button('批准并绑定部署').waitFor();
    await capture(page, folder, 'R2-before-bind-unavailable', viewport);
    await rmdir(policy);
    await rename(policy + '.good', policy);

    sql(policy, "CREATE TRIGGER reject_new_policy BEFORE INSERT ON dispositions BEGIN SELECT RAISE(ABORT,'controlled policy write failure'); END");
    proof.partial = await action(page, '/bind', 'POST', () => button('批准并绑定部署').click());
    assert.equal(proof.partial.status, 200);
    assert.equal(proof.partial.body.policy_status, 'registration_failed');
    assert.equal(proof.partial.body.policy, null);
    const binding = proof.partial.body.trace.binding;
    assert.ok(binding.outcome.deployment_digest);
    await page.getByText('已绑定并回读宿主登记', { exact: true }).waitFor();
    await button('补登记处置策略').waitFor();
    await capture(page, folder, 'R2-bound-policy-failed', viewport);
    proof.afterPartial = persisted(state);
    assert.equal(proof.afterPartial.bindings.length, proof.before.bindings.length + 1);
    assert.deepEqual(proof.afterPartial.points, proof.before.points);
    proof.partialReadback = await request(backend, operation);
    assert.ok(proof.partialReadback.body.attempts.some((row) => row.policy_status === 'not_registered' && row.trace.binding.attempt_digest === binding.attempt_digest));
    await page.reload();
    await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '部署与策略', exact: true }).click();
    await bindSelect.selectOption(JSON.stringify([binding.attempt_digest, null]));
    await page.getByText('处置策略未登记', { exact: true }).waitFor();
    await input('补登记 Unknown 处置').selectOption('recapture');
    await capture(page, folder, 'R2-recovery-action', viewport, button('补登记处置策略'));
    sql(policy, 'DROP TRIGGER reject_new_policy');
    proof.recovered = await action(page, '/policy', 'PUT', () => button('补登记处置策略').click());
    assert.equal(proof.recovered.status, 200);
    assert.equal(proof.recovered.body.policy_status, 'registered');
    assert.equal(proof.recovered.body.policy.unknown_policy, 'recapture');
    assert.deepEqual(proof.recovered.body.trace, proof.partial.body.trace);
    await page.getByText('处置策略已登记', { exact: true }).first().waitFor();
    await capture(page, folder, 'R2-policy-recovered', viewport);
    proof.retry = await request(backend, operation + '/policy', proof.recovered.request, 'PUT');
    assert.deepEqual(proof.retry, { status: 200, body: proof.recovered.body });
    proof.final = persisted(state);
    assert.deepEqual(proof.final, proof.afterPartial);
    assert.deepEqual(sql(policy, 'SELECT count(*) FROM dispositions'), [[2]]);
    const traffic = await Promise.all(network);
    assert.equal(traffic.filter((row) => row.path === operation + '/bind' && row.method === 'POST').length, 2);
    assert.deepEqual(pageErrors, []);
  } finally {
    if (page) {
      await record(join(folder, 'evidence.json'), proof);
      await record(join(folder, 'http.json'), await Promise.all(network));
      await record(join(folder, 'errors.json'), { consoleErrors, pageErrors });
      await page.close();
    }
    await app?.close();
    if (api.exitCode === null && api.signalCode === null) {
      const closed = once(api, 'close');
      api.kill();
      await closed;
    }
    log.end();
  }
}

const browser = await chromium.launch({ headless: true });
const run = { sha, tree: git('rev-parse', 'HEAD^{tree}'), browser: browser.version(), work, results: {} };
try {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 1280, height: 800 }]) {
    await edges(browser, viewport);
    run.results[viewport.width] = 'passed';
  }
} finally {
  await record(join(out, 'run.json'), run);
  await browser.close();
}
