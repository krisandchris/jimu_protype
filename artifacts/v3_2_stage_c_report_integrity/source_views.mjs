import assert from 'node:assert/strict';
import { readFile, rename, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const require = createRequire(process.env.JIMU_PLAYWRIGHT);
const { chromium } = require('playwright');
const state = process.env.JIMU_STAGE_C_STATE;
const output = process.env.JIMU_STAGE_C_OUTPUT;
const web = 'http://127.0.0.1:24062';
const missing = process.argv[2];
assert.ok(missing === 'rule' || missing === 'question');
const present = missing === 'rule' ? 'question' : 'rule';
const detached = join(state, 'question-labels.json');
const saved = JSON.parse(await readFile(join(output, 'before-restart.json')));
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM });
const out = { missing, http: [], pages: [] };
if (missing === 'question') await rename(detached, detached + '.detached');
try {
  const proof = await browser.newContext();
  async function get(path, status = 200) {
    const response = await proof.request.get(web + '/api/v1/' + path);
    assert.equal(response.status(), status);
    const body = await response.json();
    out.http.push({ path, status, body });
    return body;
  }
  const catalog = await get('evaluation-datasets');
  assert.equal(catalog.sources.find(({ kind }) => kind === missing).status, 'unavailable');
  assert.equal(catalog.sources.find(({ kind }) => kind === present).status, 'available');
  assert.equal(catalog.sources.find(({ kind }) => kind === 'catalog').status, 'available');
  assert.ok(catalog.datasets.flatMap((dataset) => dataset.usages).every((row) => row.selection.kind === present));
  assert.ok((await get('evaluation-inputs?kind=' + present)).length > 0);
  await get('evaluation-inputs?kind=' + missing, 503);
  for (const row of saved.reports) {
    const { asset_id, version, content_hash } = row.ref;
    const query = new URLSearchParams({ version, content_hash });
    assert.deepEqual(await get('evaluation-reports/' + asset_id + '?' + query), row);
  }
  await proof.close();
  const label = { rule: '算法证据', question: 'N04 证据' };
  for (const [width, height] of [[1280, 800], [1440, 900], [1920, 1080]]) {
    const context = await browser.newContext({ viewport: { width, height } });
    const page = await context.newPage();
    const prefix = [missing, width + 'x' + height].join('-');
    await page.goto(web + '/evaluations/datasets');
    const statuses = page.getByRole('list', { name: '评测来源状态' });
    await statuses.getByText(new RegExp(label[missing] + '.*不可用')).waitFor();
    await statuses.getByText(new RegExp(label[present] + '.*可用')).waitFor();
    await page.screenshot({ path: join(output, prefix + '-directory.png') });
    const main = await page.locator('main').innerText();
    assert.ok(main.includes('口罩离线样本'));
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
    await page.goto(web + (present === 'question' ? '/evaluations/blocks' : '/evaluations'));
    await page.getByRole('heading', { name: '真值与观测分布' }).waitFor();
    await page.screenshot({ path: join(output, prefix + '-available-result.png') });
    out.pages.push({ width, height, directory: main, result: await page.locator('main').innerText() });
    await context.close();
  }
} finally {
  if (missing === 'question') await rename(detached + '.detached', detached);
  await writeFile(join(output, 'source-' + missing + '.json'), JSON.stringify(out, null, 2) + '\n');
  await browser.close();
}
