import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(process.env.JIMU_PLAYWRIGHT);
const { chromium } = require('playwright');
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM, headless: true });
const output = fileURLToPath(new URL('.', import.meta.url));
const beforeUrl = process.env.JIMU_BEFORE || 'http://localhost:23822/';
const afterUrl = process.env.JIMU_AFTER || 'http://localhost:23825/';
const modules = [
  ['巡检项总览', '/'], ['算法工作台', '/algorithms'], ['能力中心', '/capabilities'],
  ['评测中心', '/evaluations'], ['场景与发布', '/scenes'], ['部署与策略', '/deployment'], ['版本与影响', '/impact'],
];
const result = { browser: browser.version(), viewports: {} };

function log(page) {
  const issues = { console: [], exceptions: [], failedResponses: [], reads: [], writes: [] };
  page.on('console', (message) => {
    if (message.type() === 'error') issues.console.push(message.text());
  });
  page.on('pageerror', (error) => issues.exceptions.push(String(error)));
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (response.status() >= 400) issues.failedResponses.push([url.pathname, response.status()]);
    if (!url.pathname.startsWith('/api/')) return;
    const method = response.request().method();
    const readOnly = method === 'GET' || ['/api/v1/scenes/read', '/api/v1/inspection/impact',
      '/api/v1/capabilities/observation-preview', '/api/v1/rules/trials', '/api/v1/rules/drafts/check'].includes(url.pathname);
    issues[readOnly ? 'reads' : 'writes'].push([method, url.pathname, response.status()]);
  });
  return issues;
}

async function inspect(page) {
  return page.evaluate(() => {
    const visible = (node) => node.getClientRects().length > 0 && getComputedStyle(node).visibility === 'visible';
    const main = document.querySelector('main');
    const content = main.querySelector(':scope > :not([hidden]):not(.crumbbar)');
    const body = content?.querySelector('.inspection-overview') || content;
    const top = document.querySelector('.topbar');
    return {
      viewport: [innerWidth, innerHeight], document: [document.documentElement.scrollWidth, document.documentElement.scrollHeight],
      main: [main.clientWidth, main.scrollWidth, main.clientHeight, main.scrollHeight],
      panelWidth: body?.getBoundingClientRect().width ?? 0,
      railWidth: document.querySelector('aside.rail')?.getBoundingClientRect().width ?? 0,
      headerBottom: top?.getBoundingClientRect().bottom ?? null,
      headings: Array.from(document.querySelectorAll('h1')).filter(visible).map((node) => node.textContent),
      navCount: Array.from(document.querySelectorAll('.rail .nav-item')).filter(visible).length,
      kpis: Array.from(document.querySelectorAll('.overview-kpis > .panel')).filter(visible).map((node) => ({
        width: node.getBoundingClientRect().width, y: node.getBoundingClientRect().y,
      })),
      rows: Array.from(document.querySelectorAll('.overview-list tbody > tr')).filter(visible).map((row) => ({
        name: row.querySelector('.overview-algorithm')?.textContent,
        actions: Array.from(row.querySelectorAll('.overview-actions :is(a, button)')).map((node) => node.textContent),
        historyActions: Array.from(row.querySelectorAll('.overview-history :is(a, button)')).map((node) => node.textContent),
      })),
      visiblePreviews: Array.from(main.querySelectorAll('pre, .rule-tree')).filter(visible).map((node) => node.className),
      contentWidth: content?.getBoundingClientRect().width ?? 0,
    };
  });
}

function geometry(data, width, height) {
  assert.deepEqual(data.document, [width, height], 'document fits viewport');
  assert.equal(data.main[0], data.main[1], 'work area has no horizontal overflow');
  assert.equal(data.navCount, 7);
  assert.equal(data.headings.length, 1);
  assert.equal(data.panelWidth, data.main[0], 'module occupies available width');
  assert.equal(data.headerBottom + data.main[2], height);
}

async function ready(page, label) {
  const marker = {
    巡检项总览: '.overview-list',
    算法工作台: '.task-list',
    能力中心: '.catalog-list',
    评测中心: '.validation-pad',
    场景与发布: '.validation-scene-list',
    部署与策略: '.inspection-split',
    版本与影响: '.inspection-actions',
  }[label];
  await page.locator(marker).filter({ visible: true }).first().waitFor();
  await page.locator('main [role=status]').filter({ hasText: /正在读取/ }).filter({ visible: true }).first()
    .waitFor({ state: 'hidden' });
  await page.evaluate(() => document.fonts.ready);
}

try {
  for (const [width, height] of [[1280, 800], [1440, 900], [1920, 1080]]) {
    const key = width + 'x' + height;
    const dir = join(output, key);
    await mkdir(dir, { recursive: true });
    const baseline = await browser.newPage({ viewport: { width, height } });
    const beforeIssues = log(baseline);
    await baseline.goto(beforeUrl);
    await ready(baseline, '巡检项总览');
    const before = await inspect(baseline);
    await baseline.screenshot({ path: join(dir, 'before-overview.png') });
    await baseline.getByRole('button', { name: '能力中心', exact: true }).click();
    await ready(baseline, '能力中心');
    await baseline.locator('.model-snippet pre').filter({ visible: true }).first().waitFor();
    const beforeCapabilities = await inspect(baseline);
    await baseline.screenshot({ path: join(dir, 'before-capabilities.png') });
    await baseline.close();

    const page = await browser.newPage({ viewport: { width, height } });
    const issues = log(page);
    const response = await page.request.get(new URL('/api/v1/inspection/overview', afterUrl).href);
    assert.equal(response.status(), 200);
    const signed = await response.json();
    assert.equal(signed.algorithm_count, 3, 'repository signed scene catalog');
    await page.goto(afterUrl);
    await ready(page, '巡检项总览');
    const overview = await inspect(page);
    geometry(overview, width, height);
    assert.equal(overview.kpis.length, 3);
    assert.equal(new Set(overview.kpis.map((kpi) => kpi.y)).size, 1);
    assert.equal(overview.rows.length, signed.algorithm_count);
    assert.equal(before.panelWidth, Math.min(overview.panelWidth, 1440));
    assert.equal(before.rows.length, overview.rows.length);
    for (const row of overview.rows) {
      assert.deepEqual(row.actions, ['详情']);
      assert.ok(row.historyActions.length > 0 && row.historyActions.every((action) => action === '详情'));
    }
    assert.equal(await page.locator('main .inspection-overview').getByText(/新增巡检项|^部署$/).count(), 0);
    assert.equal(await page.locator('.overview-list .inspection-table').evaluate((el) => el.scrollWidth - el.clientWidth), 0);
    await page.screenshot({ path: join(dir, 'after-overview.png') });

    const search = page.getByRole('searchbox', { name: '搜索巡检算法' });
    await search.fill('无对应算法');
    await page.getByText('没有符合条件的巡检算法。').waitFor();
    await search.fill(' PERSON_VISIBLE_NO_MASK ');
    assert.equal(await page.locator('.overview-list tbody > tr').count(), 1);
    await page.locator('.overview-list tbody > tr summary').click();
    const history = page.locator('.overview-history').filter({ visible: true });
    assert.equal(await history.getByRole('link', { name: /^详情 / }).count(), 1);
    await page.screenshot({ path: join(dir, 'after-overview-search-history.png') });
    const detail = page.locator('.overview-actions').getByRole('link');
    const ref = signed.rows.find((row) => row.selected.rule_ref.asset_id === 'person_visible_no_mask').selected.rule_ref;
    const href = new URL(await detail.getAttribute('href'), afterUrl);
    assert.deepEqual(['id', 'version', 'hash'].map((name) => href.searchParams.get(name)), [ref.asset_id, ref.version, ref.content_hash]);
    await detail.click();
    await page.getByRole('button', { name: '以此版本创建修订' }).waitFor();
    const ast = page.locator('details').filter({ has: page.locator('summary', { hasText: '判定 AST' }) });
    assert.equal(await ast.getAttribute('open'), null);
    assert.equal(await page.locator('.rule-tree').isVisible(), false);
    await page.screenshot({ path: join(dir, 'after-exact-rule.png') });
    await page.getByRole('button', { name: '返回巡检项总览' }).click();
    await search.waitFor();
    assert.equal(await search.inputValue(), ' PERSON_VISIBLE_NO_MASK ');
    await page.goForward();
    await page.getByRole('button', { name: '以此版本创建修订' }).waitFor();
    await page.reload();
    await page.getByRole('button', { name: '以此版本创建修订' }).waitFor();
    assert.equal(await page.locator('.rule-tree').isVisible(), false);
    await page.getByRole('button', { name: '以此版本创建修订' }).click();
    await page.getByText('AST 校验通过', { exact: true }).waitFor();
    assert.equal(await page.locator('.rule-tree').count(), 0);
    await page.getByRole('button', { name: '试算此组事实' }).click();
    const trace = page.locator('details.trial-trace');
    await trace.waitFor();
    assert.equal(await trace.getAttribute('open'), null);
    const back = page.getByRole('button', { name: '返回巡检项总览' });
    await back.click();
    await page.getByRole('dialog', { name: '离开规则编辑？' }).waitFor();
    await page.getByRole('button', { name: '继续编辑' }).click();
    await page.getByRole('button', { name: '保存新修订' }).waitFor();
    await back.click();
    await page.getByRole('button', { name: '丢弃并离开' }).click();
    await search.waitFor();

    const afterModules = {};
    for (const [label, route] of modules) {
      await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: label, exact: true }).click();
      await ready(page, label);
      assert.equal(new URL(page.url()).pathname, route);
      const observed = await inspect(page);
      geometry(observed, width, height);
      assert.deepEqual(observed.visiblePreviews, []);
      afterModules[label] = observed;
      if (label === '能力中心') {
        const disclosure = page.locator('.snippet-disclosure').filter({ visible: true });
        assert.equal(await disclosure.getAttribute('open'), null);
        assert.equal(issues.reads.filter((entry) => entry[1].endsWith('/observation-preview')).length, 0);
        await page.screenshot({ path: join(dir, 'after-capabilities.png') });
        await disclosure.locator(':scope > summary').click();
        await page.locator('.snippet-text').filter({ visible: true }).first().waitFor();
        const main = page.locator('.workbench-content');
        const scrollTop = await main.evaluate((node) => {
          node.scrollTop = 200;
          return node.scrollTop;
        });
        assert.equal(await page.locator('.topbar').evaluate((node) => node.getBoundingClientRect().top), 0);
        assert.equal(await page.evaluate(() => scrollY), 0);
        observed.testScrollOffset = scrollTop;
        await disclosure.locator(':scope > summary').click();
        assert.equal(await disclosure.getAttribute('open'), null);
      }
      if (label === '场景与发布') {
        const sceneSearch = page.getByRole('searchbox', { name: '搜索场景' });
        await sceneSearch.fill('无对应场景');
        await page.getByText('没有符合条件的场景。').waitFor();
        await sceneSearch.fill('');
        await page.getByRole('button', { name: '进入场景' }).first().click();
        const snapshot = page.locator('details').filter({ has: page.locator('summary', { hasText: '查看签发的声明快照' }) });
        await snapshot.waitFor();
        assert.equal(await snapshot.getAttribute('open'), null);
        await page.getByRole('button', { name: '返回场景列表' }).click();
        await sceneSearch.waitFor();
      }
    }
    result.viewports[key] = { before, beforeCapabilities, beforeIssues, overview, afterModules, issues };
    assert.deepEqual(issues.failedResponses, []);
    assert.deepEqual(issues.console, []);
    assert.deepEqual(issues.exceptions, []);
    assert.deepEqual(issues.writes, []);
    await page.close();
  }

  const mobile = await browser.newPage({ viewport: { width: 390, height: 844 } });
  await mobile.goto(afterUrl);
  await ready(mobile, '巡检项总览');
  await mobile.getByRole('button', { name: '主导航', exact: true }).click();
  const drawer = mobile.getByRole('dialog', { name: '工作台导航' });
  await drawer.waitFor();
  await mobile.keyboard.press('Escape');
  await drawer.waitFor({ state: 'hidden' });
  assert.equal(await mobile.getByRole('button', { name: '主导航', exact: true }).evaluate((node) => document.activeElement === node), true);
  const narrow = await inspect(mobile);
  assert.equal(narrow.document[0], 390);
  assert.equal(narrow.main[0], narrow.main[1]);
  await mobile.screenshot({ path: join(output, 'mobile-overview.png') });
  result.mobile = narrow;
  await mobile.close();
} finally {
  await writeFile(join(output, 'results.json'), JSON.stringify(result, null, 2) + '\n');
  await browser.close();
}
