import assert from 'node:assert/strict';
import { saveNavigation } from './save-navigation.mjs';
import { execFileSync, spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { createServer } from 'node:net';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = fileURLToPath(new URL('.', import.meta.url));
const root = resolve(here, '../..');
const frontend = join(root, 'frontend');
const out = resolve(process.env.FE2_OUT || here);
const require = createRequire(join(frontend, 'package.json'));
const playwright = process.env.FE2_PLAYWRIGHT || execFileSync('which', ['playwright'], { encoding: 'utf8' }).trim();
const { chromium } = createRequire(playwright)('playwright');
const { createServer: vite } = await import(pathToFileURL(require.resolve('vite')));
const source = execFileSync('git', ['rev-parse', 'HEAD'], { cwd: root, encoding: 'utf8' }).trim();
const endpoint = '/api/v1/capabilities';
const maskId = 'person_visible_no_mask';
const prototype = 'docs/ui/jimu_v3_1_workbench.html';
const sizes = [{ width: 1440, height: 900 }, { width: 1280, height: 800 }];
const names = ['01_queue', '02_business_k3', '03_live_ast', '04_blocked', '05_assembly'];
const write = (file, data) => writeFile(join(out, file), JSON.stringify(data, null, 2) + '\n');
const saveOnly = process.argv.includes('--save-navigation');
const referenceOnly = process.argv.includes('--reference-only');
const includeReference = referenceOnly || process.argv.includes('--reference');
const report = { source, prototype, states: {}, errors: {}, functional: {}, reference: {} };

async function port() {
  const socket = createServer();
  await new Promise((done) => socket.listen(0, '127.0.0.1', done));
  const value = socket.address().port;
  await new Promise((done) => socket.close(done));
  return value;
}

function measure() {
  const all = (sel) => [...document.querySelectorAll(sel)];
  const box = (el) => el.getBoundingClientRect().toJSON();
  const rect = (sel) => all(sel).map(box);
  const css = (el) => getComputedStyle(el);
  const visible = (el) => {
    const b = box(el);
    return el.checkVisibility({ checkVisibilityCSS: true }) && b.width > 0 && b.height > 0 &&
      b.left < innerWidth && b.right > 0 && b.top < innerHeight && b.bottom > 0;
  };
  const heading = document.querySelector('.algorithm-heading');
  const crumbs = document.querySelector('.crumbbar');
  const buttons = all('button').filter(visible).map((el) => ({
    name: el.innerText.trim() || el.getAttribute('aria-label'), background: css(el).backgroundColor,
    image: css(el).backgroundImage, opacity: Number(css(el).opacity),
  }));
  const oneLine = (el) => {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const centers = [];
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!node.textContent.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      for (const r of range.getClientRects()) centers.push(r.y + r.height / 2);
    }
    return { text: el.innerText.trim(), whiteSpace: css(el).whiteSpace, centers };
  };
  return {
    width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth,
    title: heading.querySelector('h1').innerText,
    crumbs: crumbs.innerText, heading: box(heading), gap: box(heading).top - box(crumbs).bottom,
    rail: rect('.rail')[0],
    returnButtons: buttons.filter(({ name }) => /^返回/.test(name ?? '')),
    filter: document.querySelector('.task-filters [aria-pressed="true"]')?.innerText,
    editorView: document.querySelector('.editor-tabs [aria-pressed="true"]')?.innerText,
    sandboxInputs: all('.fact-inputs select').map((el) => [el.getAttribute('aria-label'), el.value]),
    sandboxResult: document.querySelector('.trial-result')?.innerText,
    trace: all('.trial-trace .trace-content').filter(visible).map((el) => ({
      box: box(el), background: css(el).backgroundColor, scrollHeight: el.scrollHeight,
    })),
    tableRowsInViewport: all('.trial-table tbody tr').filter((el) => visible(el) && box(el).bottom <= innerHeight).length,
    saveDisabled: document.querySelector('.rule-editor .primary-btn')?.disabled,
    blue: buttons.filter(({ background, opacity, image }) => {
      const [r, g, b, a = 1] = background.match(/[\d.]+/g)?.map(Number) ?? [];
      return opacity === 1 && a === 1 && r < 105 && g < 160 && b - r > 70 && b - g > 25 && image === 'none';
    }),
    floating: all('body *').filter((el) => visible(el) && css(el).position === 'fixed').map((el) => el.className),
    forbidden: /原型测试|切换为产品|切换为算法|返回规则编辑/.test(document.body.innerText),
    operation: all('.task-row button, .trial-table th, .regression-case button').filter(visible).map(oneLine),
    statusBars: all('.task-row').filter(visible).map((el) => ({ origin: el.dataset.origin, width: css(el).borderLeftWidth, color: css(el).borderLeftColor })),
    broken: all('[data-broken="true"]').filter(visible).map((el) => ({ text: el.innerText, color: css(el).color })),
    editor: rect('.rule-content, .sandbox'),
    composer: rect('.composer-panel'),
    dotGrid: all('.dot-grid').filter(visible).map((el) => css(el).backgroundImage),
    links: all('.blueprint li').filter(visible).map((el) => {
      const style = getComputedStyle(el, '::after');
      return { height: style.height, border: style.borderInlineStartWidth, marker: getComputedStyle(el, '::before').content };
    }),
  };
}

function check(state, viewport, index) {
  assert.deepEqual([state.width, state.height], [viewport.width, viewport.height]);
  assert.ok(state.scrollWidth <= state.width, 'document width');
  assert.ok(state.gap >= 0 && state.gap <= 24, 'single header inset');
  assert.ok(state.blue.length <= 1, 'primary blue count');
  assert.equal(state.forbidden, false);
  assert.deepEqual(state.floating, []);
  assert.deepEqual(state.returnButtons, []);
  assert.equal(state.rail.width, 220);
  for (const { text, whiteSpace, centers } of state.operation) {
    assert.equal(whiteSpace, 'nowrap', text);
    assert.ok(centers.length && Math.max(...centers) - Math.min(...centers) <= 2, text);
  }
  if (index === 0) {
    assert.match(state.title, /待装配清单/);
    assert.match(state.crumbs, /待装配清单/);
    assert.equal(state.filter, '全部待办 2');
    assert.deepEqual(state.statusBars.map((bar) => bar.width), ['3px', '3px']);
    assert.equal(new Set(state.statusBars.map((bar) => bar.color)).size, 2);
  }
  if (index === 1) {
    assert.equal(state.editorView.trim(), '业务视图');
    assert.deepEqual(state.sandboxInputs, [['face_assessable', 'unknown'], ['mask_absent', 'false']]);
    assert.match(state.sandboxResult, /unknown\s+UNCERTAIN/);
    assert.equal(state.trace.length, 1);
    assert.equal(state.trace[0].background, 'rgb(23, 41, 67)');
    assert.ok(state.trace[0].box.height <= 112 && state.trace[0].scrollHeight > 112);
    assert.equal(state.tableRowsInViewport, 9);
    assert.equal(state.operation.filter(({ text }) => ['face_assessable', 'mask_absent', '结果'].includes(text)).length, 3);
  }
  if (index === 2 || index === 3) assert.equal(state.editorView.trim(), '实时 AST 树');
  if (index === 3) {
    assert.equal(state.saveDisabled, true);
    assert.ok(state.broken.some((node) => node.text.includes('$.root.left.right') && node.color === 'rgb(159, 18, 57)'));
  }
  if (index === 4) {
    assert.equal(state.composer.length, 2);
    assert.equal(state.composer[0].width, state.composer[1].width);
    assert.equal(state.composer[0].height, state.composer[1].height);
    assert.ok(state.composer[0].bottom >= state.height - 24);
    assert.ok(state.dotGrid.some((image) => image.startsWith('radial-gradient')));
    assert.equal(state.links.length, 4);
    assert.equal(state.links.filter((link) => link.border === '2px' && parseFloat(link.height) > 0).length, 3);
  }
}

async function settled(page) {
  await page.evaluate(async () => { await document.fonts.ready; await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))); });
}

async function candidate(browser, base, apiUrl, viewport) {
  const page = await browser.newPage({ viewport });
  const errors = report.errors[viewport.width] = { console: [], page: [] };
  page.on('console', (msg) => { if (msg.type() === 'error') errors.console.push(msg.text()); });
  page.on('pageerror', (err) => errors.page.push(err.message));
  const crumb = page.getByRole('navigation', { name: '面包屑' });
  const mainNav = page.getByRole('navigation', { name: '主导航' });
  const button = (name) => page.getByRole('button', { name, exact: true });
  const ready = () => page.getByText('AST 校验通过', { exact: true }).waitFor();
  const capture = async (i) => {
    await page.evaluate(() => window.scrollTo(0, 0));
    await settled(page);
    const name = names[i] + '_' + viewport.width;
    const state = await page.evaluate(measure);
    const png = await page.screenshot({ animations: 'disabled' });
    report.states[name] = state;
    try {
      check(state, viewport, i);
      assert.deepEqual(await page.evaluate(measure), state);
    } catch (error) {
      await mkdir(join(out, 'failed'), { recursive: true });
      await writeFile(join(out, 'failed', name + '.png'), png);
      throw error;
    }
    await writeFile(join(out, name + '.png'), png);
  };
  const post = async (route, action) => {
    const response = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/v1/' + route &&
      r.request().method() === 'POST');
    await action();
    const receipt = await response;
    const raw = await receipt.text();
    assert.equal(receipt.status(), 200, raw);
    return { request: receipt.request().postDataJSON(), status: receipt.status(), raw };
  };
  const catalog = async () => {
    const response = await fetch(apiUrl + endpoint);
    assert.equal(response.status, 200);
    return response.json();
  };
  const initial = await catalog();
  const original = initial.find((a) => a.rule_id === maskId && a.lifecycle_status === 'published');
  const ref = (a, id) => JSON.stringify([id, a.version, a.content_hash]);
  await page.goto(base);
  await mainNav.getByRole('button', { name: '算法工作台', exact: true }).click();
  await page.locator('.task-row[data-origin=draft]').waitFor();
  assert.equal(await page.locator('.task-row[data-origin=revision]').count(), 0);
  await page.getByLabel('已发布规则').selectOption(ref(original, maskId));
  await button('发起修订').click();
  await button('全部待办 2').click();
  await capture(0);
  await button('发起的发布修订 1').click();
  await page.locator('.task-row[data-origin=revision] button').click();
  await ready();
  await page.getByLabel('face_assessable', { exact: true }).selectOption('unknown');
  await page.getByLabel('mask_absent', { exact: true }).selectOption('false');
  const trial = await post('rules/trials', () => button('试算此组事实').click());
  const result = JSON.parse(trial.raw)[0].result;
  assert.equal(result.trace.nodes.at(-1).truth.value, 'unknown');
  assert.equal(result.judgment.status, 'UNCERTAIN');
  await page.locator('.trial-result[data-truth=unknown]').waitFor();
  await page.locator('.trial-trace summary').click();
  const rootTrace = page.locator('.trial-trace').getByText('$.root', { exact: true });
  await rootTrace.scrollIntoViewIfNeeded();
  assert.ok(await rootTrace.isVisible());
  const table = await post('rules/trials', () => button('生成完整真值表').click());
  await page.getByText('完整真值表（9 组）').waitFor();
  assert.equal(await page.locator('.trial-table tbody tr').count(), 9);
  await capture(1);
  await button('挂载当前输入').click();
  await page.getByLabel('face_assessable', { exact: true }).selectOption('true');
  await page.locator('.regression select').selectOption('false');
  await button('挂载当前输入').click();
  await button('实时 AST 树').click();
  await page.locator('.sandbox > details > summary').click();
  await page.locator('.sandbox > details > summary').click();
  const caseResponses = [];
  const observeCases = (response) => {
    if (new URL(response.url()).pathname === '/api/v1/rules/trials')
      caseResponses.push(response);
  };
  page.on('response', observeCases);
  await button('运行全部用例').click();
  await page.locator('.regression-case').nth(1).getByText(/通过/).waitFor();
  page.off('response', observeCases);
  assert.equal(caseResponses.length, 2);
  const regressions = await Promise.all(caseResponses.map(async (response) => ({
    request: response.request().postDataJSON(), status: response.status(), response: await response.json(),
  })));
  await button('业务视图').click();
  const guard = page.getByRole('checkbox', { name: /无法判断保护/ });
  await guard.uncheck();
  await ready();
  assert.equal(await page.getByLabel('保护字段', { exact: true }).count(), 0);
  await guard.check();
  const guardField = page.getByLabel('保护字段', { exact: true });
  await guardField.selectOption({ label: 'mask_absent' });
  await ready();
  const guardTrial = await post('rules/trials', () => button('试算此组事实').click());
  assert.equal(JSON.parse(guardTrial.raw)[0].result.trace.nodes.at(-1).truth.value, 'unknown');
  await guardField.selectOption({ label: 'face_assessable' });
  const conditions = page.getByLabel('条件字段', { exact: true });
  await button('添加条件').click();
  await ready();
  assert.equal(await conditions.count(), 3);
  await button('删除条件 person_mask_observation.face_assessable').last().click();
  await ready();
  assert.equal(await conditions.count(), 2);
  const editedCheck = await post('rules/drafts/check', () =>
    page.getByLabel('条件组合').selectOption('or'));
  await ready();
  await button('实时 AST 树').click();
  assert.equal(await page.locator('.ast-node').filter({ hasText: '$.root.left' }).getByText('OR', { exact: true }).count(), 1);
  await capture(2);
  await button('精确依赖').click();
  const broken = initial.find((a) => a.question_id === 'person_mask_observation' && a.version === '2');
  const dependency = page.getByLabel('依赖版本 person_mask_observation');
  const breakCheck = await post('rules/drafts/check', () => dependency.selectOption(ref(broken, broken.question_id)));
  const withoutVersions = (ast) => JSON.stringify(ast, (key, value) =>
    key === 'question_ref' ? value.asset_id : value);
  assert.equal(withoutVersions(breakCheck.request.rule.ast_definition),
    withoutVersions(editedCheck.request.rule.ast_definition));
  assert.deepEqual(breakCheck.request.rule.question_dependencies[0].question_ref, {
    asset_id: broken.question_id, version: broken.version, content_hash: broken.content_hash,
  });
  await page.getByRole('dialog', { name: '精确依赖' }).getByText('断点', { exact: true }).waitFor();
  await button('完成').click();
  await page.getByText('断链阻断 · 保存已禁用').waitFor();
  assert.equal(await button('保存新修订').isDisabled(), true);
  assert.deepEqual(await catalog(), initial);
  await capture(3);
  await crumb.getByRole('button', { name: '待装配清单' }).click();
  const leave = page.getByRole('dialog', { name: '离开规则编辑？' });
  await leave.waitFor();
  await button('继续编辑').click();
  assert.equal(await button('实时 AST 树').getAttribute('aria-pressed'), 'true');
  assert.ok(await page.locator('[data-broken="true"]').isVisible());
  await button('精确依赖').click();
  const originalLock = original.question_dependencies[0].question_ref;
  await dependency.selectOption(ref(originalLock, originalLock.asset_id));
  await button('完成').click();
  await ready();
  assert.equal(await button('保存新修订').isEnabled(), true);
  await crumb.getByRole('button', { name: '待装配清单' }).click();
  await button('丢弃并离开').click();
  assert.equal(await button('发起的发布修订 1').getAttribute('aria-pressed'), 'true');

  await page.locator('.task-row[data-origin=revision] button').click();
  await ready();
  const newName = original.name + ' · FE-2 核验';
  await page.getByLabel('规则名称').fill(newName);
  await ready();
  const saved = await post('rules/drafts/save', () => button('保存新修订').click());
  const stored = JSON.parse(saved.raw);
  assert.equal(stored.name, newName);
  await page.getByText(/已保存 person_visible_no_mask@/).waitFor();
  const updated = await catalog();
  assert.deepEqual(updated.find((a) => a.rule_id === maskId && a.version === stored.version), stored);
  assert.deepEqual(updated.find((a) => a.rule_id === maskId && a.version === original.version), original);
  await crumb.getByRole('button', { name: '待装配清单' }).click();
  await button('规则草稿 2').click();
  await page.locator('.task-row').filter({ hasText: newName }).waitFor();
  await button('一句话智能装配').click();
  await page.getByText('装配服务未接入', { exact: true }).waitFor();
  await page.getByLabel('巡检需求').fill('人员未佩戴口罩');
  assert.equal(await button('发送').isDisabled(), true);
  await page.getByRole('heading', { name: '需求转译对话' }).click();
  await capture(4);
  assert.deepEqual(errors, { console: [], page: [] });
  report.functional[viewport.width] = {
    trial, table, regressions, guardTrial, editedCheck, breakCheck, saved,
    checks: ['精准回读保留旧版', '断链时 SQLite 目录未变', '继续编辑保留编辑状态', '切回旧依赖恢复保存', '丢弃返回保留来源筛选', '未接入装配时禁止提交'],
  };
  await page.close();
}

async function reference(browser, viewport) {
  const page = await browser.newPage({ viewport, ignoreHTTPSErrors: true });
  if (process.env.FE2_TAILWIND_CDN) {
    await page.route('https://cdn.tailwindcss.com/3.4.17', (route) => route.fulfill({
      path: process.env.FE2_TAILWIND_CDN, contentType: 'application/javascript',
    }));
  }
  const click = (selector) => page.locator(selector).click();
  const capture = async (i) => {
    await page.evaluate(() => window.scrollTo(0, 0));
    await settled(page);
    const model = await page.locator('main h1').evaluate((el) => ({
      title: el.innerText, box: el.getBoundingClientRect().toJSON(),
      size: getComputedStyle(el).fontSize, dot: !!document.querySelector('main .dot-grid'),
    }));
    assert.ok(parseFloat(model.size) >= 16 && parseFloat(model.size) <= 18, 'prototype CSS applied');
    const file = names[i] + '_' + viewport.width;
    report.reference[file] = model;
    await page.screenshot({ path: join(out, 'reference', file + '.png'), animations: 'disabled' });
  };
  const queue = '[data-action=nav][data-nav=rules]';
  const derive = '[data-action=derive-rule-revision]';
  await page.goto(pathToFileURL(join(root, prototype)).href);
  await click(queue);
  await capture(0);
  await click('[data-action=open-walkthrough]');
  await click('[data-action=run-walkthrough][data-case=caseD]');
  await page.locator('main span').filter({ hasText: /^无法判断 \(unknown\)$/ }).waitFor();
  await capture(1);
  await click('[data-action=rule-view-mode][data-v=ast]');
  await capture(2);
  await click(queue);
  await click('[data-action=asm-open][data-id=parking_outside_marked_bay]');
  await click('[data-action=select-rule][data-id=parking_wheel_on_tactile_paving]');
  await click(derive);
  await click('[data-action=open-dep-drawer][data-mode=switch]');
  await click('[data-action=select-dep-question][data-id=parked_bicycle_geometry][data-version="2"]');
  assert.equal(await page.locator('[data-action=save-rule-draft]').isDisabled(), true);
  await capture(3);
  await page.reload();
  await click(queue);
  await click('[data-action=open-compose-direct]');
  await page.locator('[data-action=cmp-chip]').first().click();
  await page.locator('[data-action=cmp-handoff]').waitFor();
  await capture(4);
  await page.close();
}

const temp = await mkdtemp(join(tmpdir(), 'jimu-fe2-'));
let browser, api, server;
try {
  await mkdir(out, { recursive: true });
  if (includeReference) await mkdir(join(out, 'reference'), { recursive: true });
  browser = await chromium.launch();
  report.chromium = browser.version();
  process.chdir(frontend);
  for (const viewport of sizes) {
    if (includeReference) await reference(browser, viewport);
    if (referenceOnly) continue;
    const apiPort = await port();
    const apiUrl = 'http://127.0.0.1:' + apiPort;
    const python = process.env.JIMU_PYTHON || join(root, '.venv/bin/python');
    const db = join(temp, viewport.width + '.sqlite');
    api = spawn(python, [join(here, 'serve.py')], {
      cwd: root, stdio: 'inherit',
      env: { ...process.env, JIMU_ASSET_DB: db,
        JIMU_DEV_PORT: String(apiPort), PYTHONPATH: join(root, 'src') },
    });
    let available = false;
    for (let i = 0; i < 100; i++) {
      assert.equal(api.exitCode, null, 'isolated API exited');
      const response = await fetch(apiUrl + endpoint).catch(() => null);
      if (response?.ok) { available = true; break; }
      await new Promise((done) => setTimeout(done, 100));
    }
    assert.ok(available, 'isolated API catalog is ready');
    server = await vite({ root: frontend, cacheDir: join(temp, 'vite-cache'),
      server: { host: '127.0.0.1', port: 0, proxy: { '/api': apiUrl } },
    });
    await server.listen(0);
    if (saveOnly) {
      report.functional[viewport.width] = await saveNavigation(
        browser, server.resolvedUrls.local[0], apiUrl, viewport, out, python, db, root,
      );
    } else await candidate(browser, server.resolvedUrls.local[0], apiUrl, viewport);
    await server.close();
    server = undefined;
    api.kill();
    await new Promise((done) => api.once('exit', done));
    api = undefined;
  }
} finally {
  const { functional, ...measurements } = report;
  if (saveOnly) await write('save-navigation.json', { source, chromium: report.chromium, results: functional });
  else if (referenceOnly) await write('reference-dom.json', measurements);
  else {
    await write('dom.json', measurements);
    await write('http.json', functional);
  }
  await browser?.close();
  await server?.close();
  if (api && api.exitCode === null) {
    api.kill();
    await new Promise((done) => api.once('exit', done));
  }
  await rm(temp, { recursive: true, force: true });
}
