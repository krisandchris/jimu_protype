import assert from 'node:assert/strict';
import { copyFile, mkdir, rename, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const { chromium } = createRequire(process.env.JIMU_PLAYWRIGHT)('playwright');
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM, headless: true });
const out = fileURLToPath(new URL('.', import.meta.url));
const before = process.env.JIMU_BEFORE ?? 'http://127.0.0.1:23943';
const after = process.env.JIMU_AFTER ?? 'http://127.0.0.1:23944';
const result = { chromium: browser.version(), before, after, observations: {} };
const exactHref = (path, ref) => path + '?' + new URLSearchParams({
  id: ref.asset_id, version: ref.version, hash: ref.content_hash,
});
const wait = (page, predicate, value) => page.waitForFunction(predicate, value);
const path = (page) => new URL(page.url()).pathname + new URL(page.url()).search;
const button = (page, name) => page.getByRole('button', { name, exact: true });
const navigation = (page, name) => page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name, exact: true });
const overviewSearch = (page) => page.getByRole('searchbox', { name: '搜索巡检算法' });
const sceneSearch = (page) => page.getByRole('searchbox', { name: '搜索场景' });
const table = (page) => page.getByRole('region', { name: '巡检项全景清单' });

async function measure(page) {
  return page.evaluate(() => {
    const main = document.querySelector('main');
    const region = document.querySelector('.overview-list .inspection-table');
    const rect = (selector) => {
      const node = document.querySelector(selector);
      if (!node) return null;
      const { top, bottom, y, width } = node.getBoundingClientRect();
      return { top, bottom, y, width };
    };
    const focused = document.activeElement;
    return {
      main: [main.clientHeight, main.scrollHeight, main.scrollTop, main.clientWidth, main.scrollWidth],
      table: region && [region.clientHeight, region.scrollHeight, region.scrollTop, region.clientWidth, region.scrollWidth, region.scrollLeft],
      viewport: [innerWidth, innerHeight], documentWidth: document.documentElement.scrollWidth,
      topbar: rect('.topbar'), toolbar: rect('.overview-toolbar'), header: rect('.overview-list thead th'),
      tableRect: rect('.overview-list .inspection-table'), list: rect('.overview-list'),
      headingCount: document.querySelectorAll('h1').length,
      focus: [focused?.tagName, focused?.getAttribute('aria-label'), focused?.dataset.overviewTrigger ?? null],
      open: document.querySelectorAll('.overview-list tbody > tr details[open]').length,
      filter: document.querySelector('.overview-toolbar [aria-pressed=true]')?.textContent ?? null,
      query: document.querySelector('.overview-toolbar input')?.value ?? null,
    };
  });
}
const permits = ['/api/v1/scenes/read', '/api/v1/rules/drafts/check', '/api/v1/rules/trials',
  '/api/v1/capabilities/observation-preview', '/api/v1/inspection/impact'];
async function scenario(page, base, name, directory, ref) {
  await page.goto(base + '/scenes');
  const search = sceneSearch(page);
  const query = '  ' + ref.asset_id.toUpperCase() + '  ';
  await search.fill(query);
  const initialLength = await page.evaluate(() => history.length);
  await page.locator('.validation-scene-list article').filter({
    has: page.getByText(ref.asset_id + '@' + ref.version, { exact: true }),
  }).getByRole('button', { name: '进入场景' }).press('Enter');
  const compile = button(page, '提交编译出包');
  await compile.waitFor();
  const summary = { pathOnOpen: path(page), initialLength, openedLength: await page.evaluate(() => history.length) };
  await page.screenshot({ path: join(directory, name + '-scene-open.png') });
  const sceneUrl = exactHref('/scenes', ref);
  if (name === 'after') {
    assert.equal(summary.pathOnOpen, sceneUrl);
    assert.equal(summary.openedLength, initialLength + 1);
    await page.reload();
    await compile.waitFor();
    assert.equal(path(page), sceneUrl);
    await page.goBack();
    await search.waitFor();
    assert.equal(path(page), '/scenes');
    assert.equal(await search.inputValue(), query);
    await page.reload();
    await search.waitFor();
    assert.equal(await search.inputValue(), query);
    await page.goForward();
    await compile.waitFor();
    assert.equal(path(page), sceneUrl);
    assert.equal(await page.evaluate(() => history.length), initialLength + 1);
    await button(page, '返回场景列表').press('Enter');
    await search.waitFor();
    assert.equal(await search.inputValue(), query);
    assert.equal(await page.evaluate(() => history.length), initialLength + 1);
    summary.searchAfterListReload = await search.inputValue();
    summary.pathOnTopBack = path(page);
    summary.backAfterListReturn = await page.locator('.topbar-back').count();
    assert.equal(summary.backAfterListReturn, 0);
    assert.equal(summary.pathOnTopBack, '/scenes');
    await page.screenshot({ path: join(directory, name + '-scene-list-return.png') });
  }
  await page.goto(base + sceneUrl);
  await compile.waitFor();
  const beforeDirectReturn = await page.evaluate(() => history.length);
  await button(page, '返回场景列表').click();
  await search.waitFor();
  summary.directPathAfterBack = path(page);
  summary.directBackCount = await page.locator('.topbar-back').count();
  summary.directHistoryDelta = await page.evaluate(() => history.length) - beforeDirectReturn;
  await page.reload();
  if (name === 'after') {
    await search.waitFor();
    assert.equal(summary.directPathAfterBack, '/scenes');
    assert.equal(summary.directBackCount, 0);
    assert.equal(summary.directHistoryDelta, 0);
  } else {
    await compile.waitFor();
  }
  summary.directPathAfterReload = path(page);
  summary.directIsListAfterReload = await search.isVisible();
  return summary;
}

async function smokeModules(page, base) {
  const markers = [
    ['巡检项总览', '.overview-list'],
    ['算法工作台', '.task-list'],
    ['能力中心', '.catalog-list'],
    ['评测中心', '.validation-pad'],
    ['场景与发布', '.validation-scene-list'],
    ['部署与策略', '.inspection-split'],
    ['版本与影响', '.inspection-actions'],
  ];
  const modules = {};
  await page.goto(base);
  for (const [label, selector] of markers) {
    await navigation(page, label).click();
    await page.locator(selector).filter({ visible: true }).first().waitFor();
    const layout = await measure(page);
    assert.equal(layout.headingCount, 1);
    assert.equal(layout.documentWidth, layout.viewport[0]);
    assert.equal(layout.main[3], layout.main[4]);
    assert.equal(await page.locator('main :is(pre,.rule-tree):visible').count(), 0);
    modules[label] = { title: await page.locator('h1').innerText(), width: layout.main[3] };
    if (label === '能力中心') {
      const disclosure = page.locator('.snippet-disclosure:visible');
      assert.equal(await disclosure.getAttribute('open'), null);
      const preview = page.waitForResponse((response) => response.url().endsWith('/capabilities/observation-preview'));
      await disclosure.locator(':scope > summary').press('Enter');
      assert.equal((await preview).status(), 200);
      await page.locator('.snippet-text:visible').first().waitFor();
    }
    if (label === '部署与策略') {
      const help = page.getByRole('button', { name: /N01→N06 链路说明/ });
      await help.press('Enter');
      const dialog = page.getByRole('dialog', { name: 'N01→N06 运行链路' });
      await dialog.waitFor();
      await page.keyboard.press('Escape');
      await dialog.waitFor({ state: 'hidden' });
      assert.equal(await help.evaluate((element) => document.activeElement === element), true);
    }
  }
  return modules;
}

async function checkMissingTrigger(page, base, name, directory) {
  const library = process.env.JIMU_REPLAY_LIBRARY;
  const configured = process.env.JIMU_CONFIGURED_LIBRARY;
  const reduced = process.env.JIMU_REDUCED_LIBRARY;
  if (!library || !configured || !reduced) return undefined;
  const swap = async (input) => {
    await copyFile(input, library + '.replay-next');
    await rename(library + '.replay-next', library);
  };
  await page.goto(base);
  const search = overviewSearch(page);
  await search.fill('person_visible_no_mask');
  const trigger = page.locator('.overview-actions a');
  const original = new URL(await trigger.getAttribute('href'), base);
  await trigger.press('Enter');
  await button(page, '以此版本创建修订').waitFor();
  try {
    await swap(reduced);
    const refreshed = page.waitForResponse((response) => response.url().endsWith('/api/v1/inspection/overview'));
    await button(page, '返回巡检项总览').press('Enter');
    assert.equal((await refreshed).status(), 200);
    await search.waitFor();
    await wait(page, (href) => document.querySelector('.overview-actions a')?.href !== href, original.href);
    const current = new URL(await trigger.getAttribute('href'), base);
    const focus = (await measure(page)).focus;
    const summary = { originalVersion: original.searchParams.get('version'), newVersion: current.searchParams.get('version'), focus };
    assert.notEqual(summary.originalVersion, summary.newVersion);
    if (name === 'after') {
      assert.equal(summary.focus[0], 'INPUT');
      assert.equal(summary.focus[1], '搜索巡检算法');
    }
    await page.screenshot({ path: join(directory, name + '-missing-trigger.png') });
    return summary;
  } finally {
    await swap(configured);
  }
}

try {
  for (const [width, height] of [[1280, 800], [1440, 900], [1920, 1080]]) {
    const size = width + 'x' + height;
    const directory = join(out, size);
    await mkdir(directory, { recursive: true });
    result.observations[size] = {};
    for (const [name, base] of [['before', before], ['after', after]]) {
      const summary = { consoleErrors: [], pageErrors: [], httpErrors: [], writes: [] };
      result.observations[size][name] = summary;
      const page = await browser.newPage({ viewport: { width, height } });
      page.setDefaultTimeout(8000);
      page.on('console', (message) => { if (message.type() === 'error') summary.consoleErrors.push(message.text()); });
      page.on('pageerror', (error) => summary.pageErrors.push(String(error)));
      page.on('response', (response) => {
        const url = new URL(response.url());
        if (!url.pathname.startsWith('/api/')) return;
        if (response.status() >= 400) summary.httpErrors.push([url.pathname, response.status()]);
        if (response.request().method() !== 'GET' && !permits.includes(url.pathname)) summary.writes.push(url.pathname);
      });
      const response = await page.request.get(base + '/api/v1/inspection/overview');
      assert.equal(response.status(), 200);
      const signed = await response.json();
      summary.data = { rows: signed.rows.length, histories: signed.rows.map(({ history }) => history.length), online: signed.online_algorithms };
      assert.equal(signed.rows.length, 3);
      assert.ok(signed.rows.some(({ history }) => history.length >= 2));
      await page.goto(base);
      const search = overviewSearch(page);
      await search.waitFor();
      await search.fill('  ');
      for (const item of await page.locator('.overview-list tbody > tr summary').all()) await item.press('Enter');
      const region = table(page);
      await region.focus();
      summary.beforePageDown = await measure(page);
      await page.keyboard.press('PageDown');
      await page.waitForTimeout(280);
      summary.afterPageDown = await measure(page);
      await page.screenshot({ path: join(directory, name + '-pagedown.png') });
      if (name === 'after') {
        const { main, table: scroll, viewport, documentWidth, toolbar, topbar, header, tableRect, list } = summary.afterPageDown;
        assert.equal(main[2], 0);
        assert.equal(main[3], main[4]);
        assert.equal(documentWidth, viewport[0]);
        assert.ok(scroll[1] > scroll[0] && scroll[2] > 0);
        assert.equal(topbar.top, 0);
        assert.ok(toolbar.top >= topbar.bottom && toolbar.bottom <= height);
        assert.ok(Math.abs(header.top - tableRect.top) < 2);
        assert.ok(Math.abs(list.bottom - (height - 20)) < 2);
        await search.fill('not-found-for-stage-a');
        await page.getByText('没有符合条件的巡检算法。').waitFor();
        await search.fill('  ');
        await button(page, '待上线').click();
        await button(page, '全部').click();
        assert.equal(await page.locator('.overview-actions a').count(), 3);
        await region.focus();
        await page.keyboard.press('PageDown');
        await page.waitForTimeout(220);
      }

      const trigger = page.locator('.overview-history a').filter({ visible: true }).last();
      await trigger.scrollIntoViewIfNeeded();
      await trigger.focus();
      await page.waitForTimeout(100);
      const source = await measure(page);
      summary.beforeDetail = source;
      await trigger.press('Enter');
      await button(page, '以此版本创建修订').waitFor();
      summary.focusInExact = (await measure(page)).focus;
      if (name === 'after') assert.equal(summary.focusInExact[0], 'H1');
      await page.reload();
      await button(page, '以此版本创建修订').waitFor();
      summary.focusAfterExactReload = (await measure(page)).focus;
      if (name === 'after') assert.equal(summary.focusAfterExactReload[0], 'H1');
      const back = button(page, '返回巡检项总览');
      await back.press('Enter');
      await search.waitFor();
      const restored = await measure(page);
      summary.afterDetailReloadAndReturn = restored;
      await page.screenshot({ path: join(directory, name + '-overview-return.png') });
      if (name === 'after') {
        assert.equal(restored.query, '  ');
        assert.equal(restored.filter, '全部');
        assert.equal(restored.open, source.open);
        assert.equal(restored.focus[2], source.focus[2]);
        assert.equal(restored.table[2], source.table[2]);
        assert.equal(restored.main[2], 0);
        await navigation(page, '场景与发布').click();
        await sceneSearch(page).fill('parking');
        await navigation(page, '巡检项总览').click();
        assert.equal(await search.inputValue(), '');
        await search.fill(' PERSON_VISIBLE_NO_MASK ');
        await button(page, '待上线').click();
        const mainTrigger = page.locator('.overview-actions a');
        await mainTrigger.press('Enter');
        await button(page, '以此版本创建修订').waitFor();
        await button(page, '以此版本创建修订').click();
        await page.getByText('AST 校验通过', { exact: true }).waitFor();
        await back.press('Enter');
        await page.getByRole('dialog', { name: '离开规则编辑？' }).waitFor();
        await button(page, '继续编辑').press('Enter');
        await button(page, '保存新修订').waitFor();
        await back.press('Enter');
        await button(page, '丢弃并离开').press('Enter');
        await wait(page, () => document.activeElement?.classList.contains('overview-detail'));
        assert.equal(await search.inputValue(), ' PERSON_VISIBLE_NO_MASK ');
        assert.equal((await measure(page)).filter, '待上线');
        await page.goBack();
        assert.equal(await sceneSearch(page).inputValue(), 'parking');
        await page.goBack();
        assert.equal(await search.inputValue(), '  ');
        assert.equal((await measure(page)).filter, '全部');
        assert.equal((await measure(page)).table[2], source.table[2]);
        await page.goForward();
        assert.equal(await sceneSearch(page).inputValue(), 'parking');
        await page.goForward();
        assert.equal(await search.inputValue(), ' PERSON_VISIBLE_NO_MASK ');
        assert.equal((await measure(page)).filter, '待上线');
        summary.historyIsolation = true;
      }
      const sceneRows = await (await page.request.get(base + '/api/v1/scenes')).json();
      const scene = sceneRows.find((item) => item.ref.asset_id === 'nonmotor_parking');
      summary.scene = await scenario(page, base, name, directory, scene.ref);
      summary.missingTrigger = await checkMissingTrigger(page, base, name, directory);
      if (name === 'after') summary.modules = await smokeModules(page, base);
      assert.deepEqual(summary.writes, []);
      if (name === 'after') {
        assert.deepEqual(summary.consoleErrors, []);
        assert.deepEqual(summary.pageErrors, []);
        assert.deepEqual(summary.httpErrors, []);
      }
      await page.close();
    }
  }
  const mobile = await browser.newPage({ viewport: { width: 390, height: 844 } });
  await mobile.goto(after);
  await overviewSearch(mobile).waitFor();
  await table(mobile).focus();
  await mobile.keyboard.press('ArrowRight');
  await wait(mobile, () => document.querySelector('.overview-list .inspection-table').scrollLeft > 0);
  await mobile.waitForTimeout(250);
  result.mobile = await measure(mobile);
  assert.equal(result.mobile.documentWidth, 390);
  assert.ok(result.mobile.table[5] >= 32);
  assert.equal(result.mobile.focus[0], 'DIV');
  await mobile.screenshot({ path: join(out, 'mobile-horizontal.png') });
  await mobile.close();
} finally {
  await writeFile(join(out, 'results.json'), JSON.stringify(result, null, 2) + '\n');
  await browser.close();
}
