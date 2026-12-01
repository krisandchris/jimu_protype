import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const require = createRequire(process.env.JIMU_PLAYWRIGHT);
const { chromium } = require('playwright');
const output = process.env.JIMU_STAGE_C_OUTPUT;
const { healthy, report, scene } = JSON.parse(await readFile(join(output, 'selected-report-refs.json')));
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM });
const web = 'http://127.0.0.1:24068';
const records = [];
const message = '已存评测报告损坏，需核对报告存储';
try {
  for (const [width, height] of [[1280, 800], [1440, 900], [1920, 1080]]) {
    const page = await browser.newPage({ viewport: { width, height } });
    const key = width + 'x' + height;
    const events = [];
    page.on('response', response => {
      if (response.url().includes('/api/v1/')) events.push([response.status(), response.url()]);
    });
    await page.goto(web + '/evaluations');
    const status = page.getByText(message, { exact: true });
    await status.scrollIntoViewIfNeeded();
    const row = status.locator('..');
    const rowText = await row.innerText();
    for (const value of Object.values(report)) assert(rowText.includes(value), rowText);
    assert.equal(await row.evaluate(node => node.closest('a') || node.querySelector('a')), null);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
    await page.screenshot({ path: join(output, key + '-corrupt-report-list.png') });
    await page.locator('a[href*="report_id=' + healthy.asset_id + '"]').click();
    await page.getByRole('heading', { name: '本次门禁快照', exact: true }).waitFor();
    const query = new URLSearchParams({
      report_id: report.asset_id, report_version: report.version, report_hash: report.content_hash,
    });
    await page.goto(web + '/evaluations?' + query);
    const exact = page.getByRole('alert').filter({ hasText: message });
    await exact.scrollIntoViewIfNeeded();
    const exactText = await exact.innerText();
    for (const value of Object.values(report)) assert(exactText.includes(value), exactText);
    await page.screenshot({ path: join(output, key + '-corrupt-report-read.png') });
    await page.goto(web + '/scenes/validate');
    await page.getByRole('textbox', { name: '声明快照 JSON' }).fill(scene.snapshot_json);
    const [reply] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/api/v1/releases/gate')),
      page.getByRole('button', { name: '校验快照', exact: true }).click(),
    ]);
    const gate = await reply.json();
    assert.equal(gate.evaluation_issues[0].code, 'evaluation_report_corrupt');
    assert.deepEqual(gate.evaluation_issues[0].report_ref, report);
    const issue = page.getByText(message, { exact: true });
    await issue.scrollIntoViewIfNeeded();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
    await page.screenshot({ path: join(output, key + '-corrupt-report-gate.png') });
    records.push({ width, height, rowText, exactText, gate, events });
    await page.close();
  }
} finally {
  await writeFile(join(output, 'report-integrity-ui.json'), JSON.stringify(records, null, 2) + '\n');
  await browser.close();
}
