import assert from 'node:assert/strict';
import { spawn, execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { createServer } from 'node:net';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const repository = fileURLToPath(new URL('../../', import.meta.url));
const root = resolve(process.env.FE1_APP_ROOT || repository);
const frontend = join(root, 'frontend');
const require = createRequire(join(frontend, 'package.json'));
const cli = execFileSync('which', ['playwright'], { encoding: 'utf8' }).trim();
const { chromium } = createRequire(cli)('playwright');
const { createServer: vite } = await import(pathToFileURL(require.resolve('vite')));
const before = process.argv.includes('--before');
const out = resolve(process.env.FE1_OUT || fileURLToPath(new URL('.', import.meta.url)));
const shots = [
  '01_cap_blocks_1440',
  '02_cap_algo_1440',
  '03_cap_tool_empty_1440',
  '04_ref_modal_1440',
  '05_collapsed_1280',
];
const wide = { width: 1440, height: 900 };
const narrow = { width: 1280, height: 800 };
const ruleId = 'parking_outside_marked_bay';
const questionId = 'parked_bicycle_geometry';
const endpoint = '/api/v1/capabilities';
const prototype = 'docs/ui/jimu_v3_1_workbench.html';
const forbidden = [
  '原型测试',
  '账号视角',
  '切换为算法/产品',
  '切换为算法',
  '切换为产品',
  '切换为算法视角',
  '切换为产品视角',
];
const report = {
  head:
    process.env.FE1_SOURCE_REV ||
    execFileSync('git', ['rev-parse', 'HEAD'], { cwd: root, encoding: 'utf8' }).trim(),
  prototype,
  before,
  states: {},
  reference: {},
};
const write = (file, value) => writeFile(join(out, file), JSON.stringify(value, null, 2) + '\n');

function visibleToolEmptyState() {
  const text = (selector) => {
    const element = document.querySelector(selector);
    return element?.checkVisibility({ opacityProperty: true, visibilityProperty: true })
      ? element.innerText.trim()
      : null;
  };
  const breadcrumb = text('.crumbbar > .crumb-part:last-child > [aria-current="page"]');
  const selectedKind = text('.kind-row button[data-kind="tool"][aria-pressed="true"]');
  const heading = text('.tool-empty h2');
  if (
    breadcrumb !== '扩展工具' ||
    selectedKind !== '扩展工具 (0)' ||
    heading !== '当前暂无扩展工具（0）'
  )
    return null;
  return { breadcrumb, selectedKind, heading };
}

function measure({ forbidden }) {
  const box = (e) => e.getBoundingClientRect();
  const laidOut = (e) =>
    box(e).width > 0 && box(e).height > 0 && getComputedStyle(e).visibility === 'visible';
  const inViewport = (e) =>
    laidOut(e) &&
    box(e).bottom > 0 &&
    box(e).top < innerHeight &&
    box(e).right > 0 &&
    box(e).left < innerWidth;
  const all = (selector) => [...document.querySelectorAll(selector)];
  const first = (selector) => document.querySelector(selector);
  const style = (selector) => getComputedStyle(first(selector));
  const rect = (selector) => (first(selector) ? box(first(selector)).toJSON() : null);
  const textRects = (element) => {
    const result = [];
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!node.textContent.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      result.push(...range.getClientRects());
    }
    return result;
  };
  const controls = (selector) => {
    const rows = all(selector)
      .filter(laidOut)
      .map((e) => ({
        text: e.innerText.trim() || e.getAttribute('aria-label'),
        rows:
          new Set(textRects(e).map((r) => Math.round(r.top))).size ||
          (e.querySelector('svg') ? 1 : 0),
        height: box(e).height,
        writingMode: getComputedStyle(e).writingMode,
      }));
    return {
      count: rows.length,
      maxHeight: rows.length ? Math.max(...rows.map((r) => r.height)) : null,
      rows,
    };
  };
  const modal = first('dialog:modal');
  const buttons = all('button')
    .filter((e) => inViewport(e) && (!modal || modal.contains(e)))
    .map((e) => ({
      text: e.innerText.trim() || e.getAttribute('aria-label'),
      class: e.className,
      color: getComputedStyle(e).backgroundColor,
      backgroundImage: getComputedStyle(e).backgroundImage,
    }));
  const brand = buttons.filter(({ color, backgroundImage }) => {
    const [r, g, b, alpha = 1] = color.match(/[\d.]+/g)?.map(Number) ?? [];
    return (
      alpha === 1 && r < 105 && g < 160 && b - r > 70 && b - g > 25 && backgroundImage === 'none'
    );
  });
  const cornerCards = { left: [], right: [] };
  for (const e of all('body *').filter(
    (e) => inViewport(e) && getComputedStyle(e).position === 'fixed',
  )) {
    const { width, height, left, right, bottom } = box(e);
    if (bottom < innerHeight - 120 || width > innerWidth / 2 || height > innerHeight / 2) continue;
    const card = { class: e.getAttribute('class'), text: e.textContent.trim(), width, height };
    if (left < 80) cornerCards.left.push(card);
    if (right > innerWidth - 80) cornerCards.right.push(card);
  }
  const title = rect('.center-head');
  const switcher = rect('.center-head .segments');
  const content = rect('.cap-columns, .tool-empty');
  const nodes = all('.graph-node').map((e) => {
    const area = box(e);
    const name = e.querySelector('.node-name');
    const labels = [
      ...e.querySelectorAll('.node-name, .node-type, .field-tags small, .node-description'),
    ];
    return {
      kind: e.dataset.kind,
      name: name?.innerText ?? e.querySelector('strong').innerText,
      ref: e.querySelector('code').innerText,
      pills: [...e.querySelectorAll('.field-tags small')].map((p) => p.innerText),
      box: area.toJSON(),
      labelsFit: labels.every((label) =>
        textRects(label).every(
          (r) =>
            r.left >= area.left &&
            r.right <= area.right &&
            r.top >= area.top &&
            r.bottom <= area.bottom,
        ),
      ),
      unobstructed: labels.every((label) =>
        textRects(label).every((r) =>
          e.contains(document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2)),
        ),
      ),
    };
  });
  const backdrop = modal ? getComputedStyle(modal, '::backdrop').backgroundColor : null;
  const bodyText =
    document.body.innerText +
    '\n' +
    all('[aria-label], [title]')
      .filter(laidOut)
      .map((e) => [e.getAttribute('aria-label'), e.getAttribute('title')].join(' '))
      .join('\n');
  return {
    width: innerWidth,
    height: innerHeight,
    dpr: devicePixelRatio,
    scrollWidth: Math.max(document.body.scrollWidth, document.documentElement.scrollWidth),
    selection: first('.asset-row[aria-pressed=true]')?.innerText ?? null,
    detail: first('.detail h2')?.innerText ?? null,
    lifecycle: first('.detail-title .life')?.innerText ?? null,
    ref: first('.detail .ref-chip')?.innerText ?? null,
    view: first('.segments button[aria-pressed=true]')?.innerText ?? null,
    header: {
      box: title,
      switcher,
      content,
      gap: content ? content.top - title.bottom : null,
      containsSwitcher: !!switcher,
      color: style('.center-head').backgroundColor,
      titleSize: style('.center-head h1').fontSize,
      fontFamily: style('.center-head h1').fontFamily,
    },
    rail: { width: rect('.rail').width, background: style('.rail').backgroundColor },
    canvas: style('.shell').backgroundColor,
    tables: {
      headers: controls('.center th'),
      rowActions: controls('.fields-table td:last-child button, .field-form button'),
      detailActions: controls('.detail-actions button, .id-row > .soft-btn'),
      modalActions: controls('dialog:modal .dialog-foot button'),
    },
    buttons,
    brand,
    forbidden: Object.fromEntries(forbidden.map((term) => [term, bodyText.includes(term)])),
    cornerCards,
    empty: first('.tool-empty')?.innerText ?? null,
    selectedKind: first('.kind-row [aria-pressed=true]')?.innerText ?? null,
    gridClass: first('.graph-canvas')?.className ?? null,
    grid: first('.graph-canvas')
      ? {
          image: style('.graph-canvas').backgroundImage,
          size: style('.graph-canvas').backgroundSize,
          color: style('.graph-canvas').backgroundColor,
        }
      : null,
    nodes,
    modal: modal
      ? {
          title: modal.querySelector('h2').innerText,
          values: [...modal.querySelectorAll('dd')].map((e) => e.innerText),
          backdrop,
          box: box(modal).toJSON(),
        }
      : null,
  };
}

function checkControls(controls, applicable, label) {
  assert.equal(controls.count > 0, applicable, label + ' applicability');
  for (const row of controls.rows) {
    assert.equal(row.writingMode, 'horizontal-tb', label);
    assert.equal(row.rows, 1, label);
    assert.ok(row.height <= 40 && row.text, label + ' height and label');
  }
}

function checkLayout(state, viewport, index) {
  assert.deepEqual([state.width, state.height, state.dpr], [viewport.width, viewport.height, 1]);
  assert.ok(state.scrollWidth <= state.width);
  assert.equal(state.canvas, 'rgb(245, 247, 250)');
  assert.equal(state.rail.background, 'rgb(248, 250, 252)');
  assert.equal(state.rail.width, index === 4 ? 64 : 220);
  assert.equal(state.header.containsSwitcher, true);
  assert.equal(state.header.color, 'rgb(255, 255, 255)');
  assert.equal(state.header.titleSize, '18px');
  assert.equal(state.header.gap, 16);
  assert.equal(
    state.header.switcher.top >= state.header.box.top &&
      state.header.switcher.bottom <= state.header.box.bottom,
    true,
  );
  assert.ok(state.buttons.length > 0 && state.brand.length <= 1);
  assert.equal(Object.values(state.forbidden).some(Boolean), false);
  assert.deepEqual(state.cornerCards, { left: [], right: [] });
  checkControls(state.tables.headers, [0, 3, 4].includes(index), 'published field headers');
  checkControls(state.tables.rowActions, false, 'published or absent field actions');
  checkControls(state.tables.detailActions, [0, 3, 4].includes(index), 'detail actions');
  checkControls(state.tables.modalActions, index === 3, 'modal actions');
}

async function capture(page, name, folder = '') {
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: join(out, folder, name + '.png'), animations: 'disabled' });
}

async function captureReference(browser) {
  const page = await browser.newPage({
    viewport: wide,
    deviceScaleFactor: 1,
    ignoreHTTPSErrors: true,
  });
  await page.goto(pathToFileURL(join(root, prototype)).href);
  await page.locator('[data-action=nav][data-nav=capabilities]').click();
  await page
    .locator('[data-action=select-cap][data-id=parked_bicycle_geometry][data-version="1"]')
    .click();
  const snap = async (index) => {
    const headline = page.getByRole('heading', { name: '能力中心', exact: true });
    const card = headline.locator(
      'xpath=ancestor::*[contains(concat(" ",normalize-space(@class)," ")," card-surface ")][1]',
    );
    const box = await card.boundingBox();
    assert.ok(box && box.width > 600 && box.height < 180, 'prototype Tailwind CDN loaded');
    report.reference[shots[index]] = {
      card: box,
      titleSize: await headline.evaluate((e) => getComputedStyle(e).fontSize),
      viewport: page.viewportSize(),
      dpr: await page.evaluate(() => devicePixelRatio),
      demoMarker: await page.locator('[data-action=toggle-demo-tray]').isVisible(),
      sidebar: await page.locator('aside').boundingBox(),
    };
    await capture(page, shots[index], 'reference');
  };
  await snap(0);
  await page.locator('[data-action=cap-view][data-v=algo]').click();
  await page.locator('[data-action=cap-algo-sel][data-id=parking_outside_marked_bay]').click();
  await snap(1);
  await page.locator('[data-action=cap-view][data-v=block]').click();
  await page.locator('[data-action=cap-tab][data-tab=tool]').click();
  await snap(2);
  await page.locator('[data-action=cap-tab][data-tab=question]').click();
  await page.locator('[data-action=inspect-ref][data-id=parked_bicycle_geometry]').click();
  await snap(3);
  await page.locator('[data-action=close-overlay]').last().click();
  await page.setViewportSize(narrow);
  await page.locator('[data-action=toggle-sidebar]').click();
  await page
    .locator('aside')
    .evaluate((e) => Promise.all(e.getAnimations().map((a) => a.finished)));
  await snap(4);
  await page.close();
}

async function waitForCatalog(url, process) {
  for (let i = 0; i < 100; i++) {
    assert.equal(process.exitCode, null, 'development API exited');
    const response = await fetch(url).catch(() => null);
    if (response?.ok) return response.json();
    await new Promise((done) => setTimeout(done, 100));
  }
  throw new Error('Development API did not serve the catalog');
}

const temp = await mkdtemp(join(tmpdir(), 'jimu-fe1-'));
let api, server, browser;
try {
  await mkdir(out, { recursive: true });
  await mkdir(join(out, 'before'), { recursive: true });
  await mkdir(join(out, 'reference'), { recursive: true });
  const probe = createServer();
  await new Promise((done) => probe.listen(0, '127.0.0.1', done));
  const port = probe.address().port;
  await new Promise((done) => probe.close(done));
  const { JIMU_ASSET_DB, ...env } = process.env;
  api = spawn(
    process.env.JIMU_PYTHON || join(repository, '.venv/bin/python'),
    ['scripts/local-api.py'],
    {
      cwd: frontend,
      env: { ...env, XDG_STATE_HOME: temp, JIMU_DEV_PORT: String(port) },
      stdio: 'inherit',
    },
  );
  const apiUrl = 'http://127.0.0.1:' + port;
  const catalog = await waitForCatalog(apiUrl + endpoint, api);
  report.catalog = catalog.map((a) => ({
    kind: a.asset_type,
    name: a.name,
    id: a[a.asset_type + '_id'],
    version: a.version,
    content_hash: a.content_hash,
    lifecycle: a.lifecycle_status,
  }));
  const rule = catalog.find((a) => a.rule_id === ruleId && a.lifecycle_status === 'published');
  const lock = rule.question_dependencies.find(
    (d) => d.question_ref.asset_id === questionId,
  ).question_ref;
  const question = catalog.find(
    (a) =>
      a.question_id === lock.asset_id &&
      a.version === lock.version &&
      a.content_hash === lock.content_hash &&
      a.lifecycle_status === 'published',
  );
  assert.ok(question);
  const subjectLock = rule.applicable_subject_refs[0];
  const subject = catalog.find(
    (a) =>
      a.subject_id === subjectLock.asset_id &&
      a.version === subjectLock.version &&
      a.content_hash === subjectLock.content_hash,
  );
  assert.ok(subject);
  report.graphQuestionLock = lock;
  report.toolCount = catalog.filter((a) => a.asset_type === 'tool').length;
  assert.equal(report.toolCount, 0);
  process.chdir(frontend);
  server = await vite({
    root: frontend,
    cacheDir: join(temp, 'vite-cache'),
    server: { host: '127.0.0.1', port: 0, proxy: { '/api': apiUrl } },
  });
  await server.listen(0);
  browser = await chromium.launch();
  report.chromium = browser.version();
  if (before || process.argv.includes('--reference')) await captureReference(browser);
  const page = await browser.newPage({ viewport: wide, deviceScaleFactor: 1 });
  const errors = { console: [], page: [] };
  page.on('console', (m) => {
    if (m.type() === 'error') errors.console.push(m.text());
  });
  page.on('pageerror', (e) => errors.page.push(e.message));
  report.errors = errors;
  const catalogResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === endpoint && response.request().method() === 'GET',
  );
  await page.goto(server.resolvedUrls.local[0]);
  const browserCatalog = await catalogResponse;
  assert.equal(browserCatalog.status(), 200);
  const browserToolCount = (await browserCatalog.json()).filter(
    (a) => a.asset_type === 'tool',
  ).length;
  assert.equal(browserToolCount, report.toolCount);
  const selectQuestion = () => page.locator('.asset-row').filter({ hasText: questionId }).click();
  const snap = async (index) => {
    const needsToolState = !before && index === 2;
    await page.evaluate(() => document.fonts.ready);
    if (needsToolState) {
      const settled = await page.waitForFunction(visibleToolEmptyState);
      await settled.dispose();
    }
    const state = await page.evaluate(measure, { forbidden });
    state.errorCounts = { console: errors.console.length, page: errors.page.length };
    if (!before) checkLayout(state, index === 4 ? narrow : wide, index);
    if (needsToolState) {
      const visible = await page.evaluate(visibleToolEmptyState);
      assert.ok(visible, 'tool empty-state DOM at capture');
      assert.equal(state.selectedKind, visible.selectedKind);
      assert.match(state.empty, /当前暂无扩展工具（0）/);
      assert.equal(state.selection, null);
      const png = await page.screenshot({ animations: 'disabled' });
      assert.deepEqual(await page.evaluate(visibleToolEmptyState), visible);
      await writeFile(join(out, shots[index] + '.png'), png);
      state.toolEmptyEvidence = {
        ...visible,
        endpoint,
        status: browserCatalog.status(),
        toolCount: browserToolCount,
      };
    } else {
      await capture(page, shots[index], before ? 'before' : '');
    }
    report.states[shots[index]] = state;
    return state;
  };
  const checkQuestion = (state) => {
    assert.equal(state.view, '积木视图');
    assert.equal(state.detail, question.name);
    assert.equal(state.lifecycle, '已发布');
    assert.equal(state.ref, lock.asset_id + '@' + lock.version);
    assert.ok(state.selection.includes(state.ref));
  };
  await page.locator('.asset-row[aria-pressed=true]').filter({ hasText: questionId }).waitFor();
  const blocks = await snap(0);
  if (!before) checkQuestion(blocks);
  await page.getByRole('button', { name: '算法视图', exact: true }).click();
  await page.locator('.asset-row').filter({ hasText: ruleId }).click();
  const graph = await snap(1);
  if (!before) {
    assert.equal(graph.view, '算法视图');
    assert.ok(graph.gridClass.split(' ').includes('dot-grid'));
    assert.match(graph.grid.image, /radial-gradient\(rgb\(203, 213, 225\)/);
    assert.equal(graph.grid.size, '16px 16px');
    assert.deepEqual(
      graph.nodes.map((n) => n.kind),
      ['rule', 'question', 'subject'],
    );
    assert.ok(
      graph.nodes.every((n) => n.labelsFit && n.unobstructed && /\p{Script=Han}/u.test(n.name)),
    );
    assert.ok(graph.nodes[0].name.length > 11 && graph.nodes[0].name === rule.name);
    assert.deepEqual(
      graph.nodes.map((n) => n.name),
      [rule.name, question.name, subject.name],
    );
    assert.ok(
      graph.nodes[0].box.bottom < graph.nodes[1].box.top &&
        graph.nodes[1].box.bottom < graph.nodes[2].box.top,
    );
    assert.deepEqual(
      graph.nodes[1].pills,
      question.output_fields.map((f) => f.field_key),
    );
    assert.equal(graph.nodes[1].ref, lock.asset_id + '@' + lock.version);
    await page.locator('.graph-node[data-kind=question]').click();
    const returned = await page.evaluate(measure, { forbidden });
    checkQuestion(returned);
    await page.locator('.ref-chip').click();
    const values = await page.locator('dialog:modal dd').allTextContents();
    assert.deepEqual(values, ['question', lock.asset_id, lock.version, lock.content_hash]);
    report.graphDrillThrough = {
      view: returned.view,
      selected: returned.selection,
      modalValues: values,
    };
    await page.keyboard.press('Escape');
    await page
      .getByRole('navigation', { name: '面包屑' })
      .getByRole('button', { name: '算法视图' })
      .click();
    await page.locator('.graph-canvas').waitFor();
  }
  await page.getByRole('button', { name: '积木视图', exact: true }).click();
  await page.locator('.kind-row [data-kind=tool]').click();
  await snap(2);
  await page.locator('.kind-row [data-kind=question]').click();
  await selectQuestion();
  await page.locator('.ref-chip').click();
  const dialog = await snap(3);
  if (!before) {
    checkQuestion(dialog);
    assert.deepEqual(dialog.modal.values, [
      'question',
      lock.asset_id,
      lock.version,
      lock.content_hash,
    ]);
    assert.equal(dialog.brand.length, 1);
  }
  await page.keyboard.press('Escape');
  await page.setViewportSize(narrow);
  await page.getByRole('button', { name: '折叠侧栏' }).click();
  const collapsed = await snap(4);
  if (!before) {
    checkQuestion(collapsed);
    await page.getByRole('button', { name: '派生修订' }).click();
    await page.getByLabel('新版本号').fill('fe1-review-draft');
    const draft = page.waitForResponse((r) => r.url().endsWith(endpoint + '/change') && r.ok());
    await page.getByRole('button', { name: '创建草稿' }).click();
    const created = await (await draft).json();
    assert.equal(created.lifecycle_status, 'draft');
    assert.equal(created.version, 'fe1-review-draft');
    await page.locator('.field-form').first().waitFor();
    report.draftOperations = {
      created: { id: created.question_id, version: created.version },
      viewports: [],
    };
    for (const viewport of [narrow, wide]) {
      await page.setViewportSize(viewport);
      if (viewport === wide) await page.getByRole('button', { name: '展开侧栏' }).click();
      const state = await page.evaluate(measure, { forbidden });
      report.draftOperations.viewports.push(state);
      assert.ok(state.scrollWidth <= state.width && state.brand.length <= 1);
      assert.equal(Object.values(state.forbidden).some(Boolean), false);
      assert.deepEqual(state.cornerCards, { left: [], right: [] });
      checkControls(state.tables.headers, false, 'draft label-based editor has no table');
      checkControls(state.tables.detailActions, true, 'draft detail operations');
      checkControls(state.tables.rowActions, true, 'draft row operations');
      assert.equal(state.tables.rowActions.count, question.output_fields.length);
    }
    assert.deepEqual(errors, { console: [], page: [] });
  }
} catch (error) {
  report.failure = error.message;
  throw error;
} finally {
  await write(before ? 'before.json' : 'dom.json', report);
  await browser?.close();
  await server?.close();
  if (api && api.exitCode === null) {
    const exited = new Promise((done) => api.once('exit', done));
    api.kill();
    await exited;
  }
  await rm(temp, { recursive: true, force: true });
}
