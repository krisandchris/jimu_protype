import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { gzipSync } from 'node:zlib';

const [proof, web] = process.argv.slice(2);
const { chromium } = createRequire(process.env.JIMU_PLAYWRIGHT)('playwright');
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM });
const input = JSON.parse(await readFile(join(proof, 'inputs.json')));
const refKey = (ref) => JSON.stringify([ref.asset_id, ref.version, ref.content_hash]);
const raw = await fetch(web + '/api/v1/inspection/versions');
assert(raw.ok);
const versions = await raw.json();
const before = versions.find(({ ref }) => ref.asset_id === 'person_mask_observation' && ref.version === '1').ref;
const after = versions.find(({ ref }) => ref.asset_id === before.asset_id && ref.version === 'stage-e').ref;
const network = [];
const pending = [];
const cases = {};
const button = (page, name) => page.getByRole('button', { name, exact: true });
const link = (page, name) => page.getByRole('link', { name, exact: true });
const api = (path, method) => (res) => new URL(res.url()).pathname === '/api/v1/' + path && res.request().method() === method;

async function snap(page, dir, name) {
  const dom = await page.evaluate(() => {
    const main = document.querySelector('main');
    return { text: main.innerText, crumb: document.querySelector('.crumbbar').innerText,
      width: main.clientWidth, scroll: main.scrollWidth, topbars: document.querySelectorAll('.topbar').length };
  });
  assert.equal(dom.width, dom.scroll);
  assert.equal(dom.topbars, 1);
  await writeFile(join(dir, name + '.dom.json'), JSON.stringify(dom, null, 2));
  await page.screenshot({ path: join(dir, name + '.png'), animations: 'disabled' });
}

try {
  for (const [width, height] of [[1280, 800], [1440, 900], [1920, 1080]]) {
    const size = width + 'x' + height;
    const dir = join(proof, size);
    await mkdir(dir);
    const page = await browser.newPage({ viewport: { width, height } });
    page.on('response', (res) => {
      const path = new URL(res.url()).pathname;
      if (!path.startsWith('/api/v1/')) return;
      const row = { size, path, method: res.request().method(), request: res.request().postDataJSON(), status: res.status() };
      network.push(row);
      pending.push(res.json().then((body) => { row.body = body; }).catch(() => { row.aborted = true; }));
    });
    const postCount = () => network.filter((r) => r.size === size && r.path.endsWith('/inspection/impact')).length;
    const errors = [];
    page.on('pageerror', (err) => errors.push(String(err)));
    await page.goto(web + '/impact');
    const asset = page.getByLabel('对比对象');
    const baseline = page.getByLabel('基准版本').and(page.locator('select'));
    const target = page.getByLabel('目标版本').and(page.locator('select'));
    await asset.locator('option').nth(1).waitFor({ state: 'attached' });
    assert.equal(postCount(), 0);
    const nextVersion = 'repair-' + width;
    assert.equal(await target.locator('option', { hasText: nextVersion }).count(), 0);
    await asset.selectOption(before.asset_id);
    await baseline.selectOption(refKey(before));
    await target.selectOption(refKey(after));
    await link(page, '查看基准版详情').click();
    await button(page, '派生修订').click();
    const dialog = page.getByRole('dialog', { name: '派生修订' });
    await dialog.getByLabel('新版本号').fill(nextVersion);
    const created = page.waitForResponse(api('capabilities/change', 'POST'));
    await dialog.locator('button[type=submit], button.primary-btn').click();
    assert((await created).ok());
    await page.getByLabel('任务描述').fill('阶段 E 返修 · 从精确问项录入正常修订。');
    const saved = page.waitForResponse(api('capabilities/change', 'POST'));
    await button(page, '保存草稿').click();
    const stored = await (await saved).json();
    assert.equal(stored.version, nextVersion);
    const newRef = { asset_id: stored.question_id, version: stored.version, content_hash: stored.content_hash };
    const refresh = page.waitForResponse(api('inspection/versions', 'GET'));
    await button(page, '返回版本与影响').click();
    assert((await refresh).ok());
    await target.locator('option', { hasText: nextVersion }).waitFor({ state: 'attached' });
    assert.equal(await baseline.inputValue(), refKey(before));
    assert.equal(await target.inputValue(), refKey(after));
    assert.equal(postCount(), 1);
    await snap(page, dir, '01-refresh-preserves-pair');
    if (width === 1440) {
      let start;
      let finish;
      const fetched = new Promise((resolve) => { start = resolve; });
      const held = new Promise((resolve) => { finish = resolve; });
      await link(page, '查看基准版详情').click();
      await page.route('**/inspection/versions', async (route) => {
        const response = await route.fetch();
        start();
        await held;
        await route.fulfill({ response });
      }, { times: 1 });
      await button(page, '返回版本与影响').click();
      await fetched;
      const reverse = page.waitForResponse(api('inspection/impact', 'POST'));
      await button(page, '互换').click();
      assert.deepEqual((await (await reverse).json()).diff.before, after);
      const directory = page.waitForResponse(api('inspection/versions', 'GET'));
      finish();
      assert((await directory).ok());
      await page.getByRole('heading', { name: '字段契约差异' }).waitFor();
      assert.equal(await baseline.inputValue(), refKey(after));
      assert.equal(postCount(), 2);
      const restored = page.waitForResponse(api('inspection/impact', 'POST'));
      await button(page, '互换').click();
      assert.deepEqual((await (await restored).json()).diff.before, before);
    }
    const exact = page.waitForResponse(api('inspection/impact', 'POST'));
    await target.selectOption(refKey(newRef));
    const impact = await (await exact).json();
    assert.deepEqual(impact.diff.after, newRef);
    const policy = link(page, '查看策略').first();
    const href = new URL(await policy.getAttribute('href'), web);
    assert.equal(href.searchParams.get('deployment'), input.point.deployment_digest);
    assert.equal(href.searchParams.get('bundle'), input.bundle);
    await snap(page, dir, '02-new-exact-comparison');
    await policy.click();
    const point = page.locator('.runtime-feedback summary').filter({ hasText: input.point.point });
    await point.click();
    await page.getByText('stage-e-repair-managed-clean', { exact: true }).waitFor();
    await snap(page, dir, '03-linked-archive');
    assert.deepEqual(errors, []);
    cases[size] = { newRef, refreshComparisonRequests: 0, managedLink: href.pathname + href.search };
    await page.close();
  }
} finally {
  await Promise.allSettled(pending);
  await browser.close();
  await writeFile(join(proof, 'browser.json'), JSON.stringify(cases, null, 2));
  await writeFile(join(proof, 'browser-http.json.gz'), gzipSync(JSON.stringify(network, null, 2)));
}
