import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const require = createRequire(process.env.JIMU_PLAYWRIGHT);
const { chromium } = require('playwright');
const output = process.env.JIMU_STAGE_C_OUTPUT;
const web = process.env.JIMU_STAGE_C_WEB ?? 'http://127.0.0.1:24062';
const previous = JSON.parse(await readFile(join(output, 'before-restart.json')));
const processIds = JSON.parse(await readFile(join(output, 'api-processes.json')));
assert.notEqual(processIds.original, processIds.restarted);
const timeline = [];
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
async function call(method, path, request, status = 200) {
  const response = await context.request.fetch(web + '/api/v1/' + path, { method, data: request });
  const json = await response.json();
  timeline.push({ method, path, request, response: json, status: response.status() });
  assert.equal(response.status(), status, response.status() + ' ' + JSON.stringify(json));
  return json;
}
try {
  const [first] = previous.reports;
  // The configured installation source was removed before restarting the API.
  await call('GET', 'evaluation-inputs?kind=rule', undefined, 503);
  for (const { snapshot, ref } of previous.reports) {
    const query = new URLSearchParams({ version: ref.version, content_hash: ref.content_hash });
    assert.deepEqual(await call('GET', `evaluation-reports/${ref.asset_id}?${query}`), { snapshot, ref });
  }
  const release = await call('POST', 'scenes/read', { ref: previous.published.ref });
  assert.deepEqual(release.evaluation_lock, previous.published.evaluation_lock);
  const bundle = (await call('POST', 'scenes/compile', { ref: previous.published.ref })).bundle;
  assert.equal(bundle.bundle_hash, previous.bind.bundle_digest);
  const current = await call('GET', 'operations');
  const attempt = current.attempts.find(({ trace }) => trace.binding.attempt_digest === previous.installed.trace.binding.attempt_digest);
  assert.deepEqual(attempt.launch_evaluation, previous.installed.launch_evaluation);
  const rebound = await call('POST', 'operations/bind', previous.bind);
  assert.deepEqual(rebound.launch_evaluation, previous.installed.launch_evaluation);
  const page = await context.newPage();
  const query = new URLSearchParams({ report_id: first.ref.asset_id, report_version: first.ref.version, report_hash: first.ref.content_hash });
  await page.goto(web + '/evaluations?' + query);
  await page.getByRole('heading', { name: '本次门禁快照' }).waitFor();
  const dom = await page.getByRole('region', { name: '锁定的门禁指标' }).innerText();
  assert.ok(dom.includes('0.8'));
  assert.ok(dom.includes('0.4'));
  assert.ok(dom.includes('已停用'));
  await page.screenshot({ path: join(output, 'restart-old-report.png'), animations: 'disabled' });
  await writeFile(join(output, 'restart-dom.txt'), dom + '\n');
} finally {
  await writeFile(join(output, 'restart-http.json'), JSON.stringify(timeline, null, 2) + '\n');
  await browser.close();
}
