import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';

const { chromium } = createRequire(process.env.JIMU_PLAYWRIGHT)('playwright');
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM, headless: true });
const empty = process.env.JIMU_EMPTY || 'http://127.0.0.1:23864';
const unconfigured = process.env.JIMU_UNCONFIGURED || 'http://127.0.0.1:23866';
const product = process.env.JIMU_PRODUCT || 'http://127.0.0.1:23862';
const out = new URL('.', import.meta.url);
const results = { browser: browser.version(), calls: [] };
const screenshot = (page, file) => page.screenshot({ path: new URL(file, out).pathname, animations: 'disabled' });
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.pathname.startsWith('/api/')) results.calls.push([url.origin, response.request().method(), url.pathname, response.status()]);
  });
  await page.goto(empty + '/algorithms/manual');
  await page.getByText('能力中心需要至少一个观察主体和问项版本。').waitFor();
  assert.ok(await page.getByRole('button', { name: '继续配置判定' }).isDisabled());
  await screenshot(page, 'empty-manual.png');
  await page.goto(unconfigured + '/capabilities');
  await page.getByRole('heading', { name: '无法读取能力目录' }).waitFor();
  await screenshot(page, 'unconfigured-capabilities.png');
  const exact = '?id=stage_b_person_1280&version=1&hash=sha256%3A' + '0'.repeat(64);
  await page.goto(product + '/algorithms' + exact);
  await page.getByText('未找到对应的精确规则版本。').waitFor();
  await screenshot(page, 'rejected-exact-reference.png');
  assert.ok(results.calls.every(([, method]) => method === 'GET'));
  await page.goto(product + '/algorithms/manual');
  await page.getByLabel('规则名称').fill('尝试使用已有规则标识');
  await page.getByLabel('新算法标识').fill('stage_b_person_1280');
  for (const [label, pattern] of [['观察主体', /person@1/], ['观察问项', /person_mask_observation@1$/]]) {
    const list = page.getByRole('combobox', { name: new RegExp('^' + label) });
    await list.selectOption(await list.getByRole('option', { name: pattern }).getAttribute('value'));
  }
  await page.getByLabel('触发字段').selectOption('mask_absent');
  const [collision] = await Promise.all([
    page.waitForResponse((response) => new URL(response.url()).pathname === '/api/v1/rules/drafts/check'),
    page.getByRole('button', { name: '继续配置判定' }).click(),
  ]);
  assert.equal(collision.status(), 422);
  results.duplicateRule = await collision.json();
  assert.match(JSON.stringify(results.duplicateRule), /rule_id_exists/);
  assert.ok(await page.getByRole('button', { name: '保存巡检项草稿' }).isDisabled());
  await page.getByText(/rule_id_exists/).waitFor();
  await screenshot(page, 'duplicate-rule.png');
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '能力中心' }).click();
  await page.getByRole('dialog', { name: '离开规则编辑？' }).getByRole('button', { name: '丢弃并离开' }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(product + '/algorithms');
  const mobileMenu = page.getByRole('button', { name: '主导航' });
  await mobileMenu.click();
  await page.getByRole('dialog', { name: '工作台导航' }).waitFor();
  await page.keyboard.press('Escape');
  assert.equal(await page.evaluate(() => document.activeElement.textContent.trim()), '主导航');
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
  await screenshot(page, '390x844-algorithm-home.png');
  await page.getByRole('button', { name: /Agent 沟通/ }).click();
  await page.getByText('装配服务未接入', { exact: true }).waitFor();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
  await screenshot(page, '390x844-agent.png');
  results.checked = ['empty-manual', 'unconfigured-capabilities', 'wrong-hash', 'duplicate-rule', 'mobile-menu-escape-focus', 'mobile-agent'];
  await writeFile(new URL('edge.json', out), JSON.stringify(results, null, 2) + '\n');
} finally {
  await browser.close();
}
