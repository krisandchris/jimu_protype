import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const require = createRequire(process.env.JIMU_PLAYWRIGHT);
const { chromium } = require('playwright');
const output = process.env.JIMU_STAGE_C_OUTPUT;
const saved = JSON.parse(await readFile(join(output, 'before-restart.json'))).published;
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM });
const outputRows = [];
const web = 'http://127.0.0.1:24062';
try {
  for (const [width, height] of [[1280, 800], [1440, 900], [1920, 1080]]) {
    const page = await browser.newPage({ viewport: { width, height } });
    const key = width + 'x' + height;
    await page.goto(web + '/scenes/validate');
    await page.getByRole('textbox', { name: '声明快照 JSON' }).fill(saved.snapshot_json);
    const [reply] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/api/v1/releases/gate')),
      page.getByRole('button', { name: '校验快照', exact: true }).click(),
    ]);
    const response = await reply.json();
    assert.equal(response.evaluation_issues[0].code, 'release_evaluation_lock_corrupt');
    const issue = page.getByText('已存发布评测锁损坏，需核对资产库中的签发记录', { exact: true });
    await issue.scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(output, key + '-corrupt-lock-gate.png') });
    const query = new URLSearchParams({
      id: saved.ref.asset_id, version: saved.ref.version, hash: saved.ref.content_hash,
    });
    await page.goto(web + '/scenes?' + query);
    const read = page.getByRole('alert').filter({ hasText: '已存发布评测锁损坏' });
    await read.waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
    await page.screenshot({ path: join(output, key + '-corrupt-locked-scene.png') });
    outputRows.push({ width, height, gate: response, read: await read.innerText() });
    await page.close();
  }
} finally {
  await writeFile(join(output, 'corrupt-gate-ui.json'), JSON.stringify(outputRows, null, 2) + '\n');
  await browser.close();
}
