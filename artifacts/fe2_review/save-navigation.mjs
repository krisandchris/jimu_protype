import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { join } from 'node:path';

const path = '/api/v1/rules/drafts/save';
const name = 'person_visible_no_mask';

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

export async function saveNavigation(browser, base, apiUrl, viewport, out, python, db, root) {
  const page = await browser.newPage({ viewport });
  const consoleErrors = [];
  const pageErrors = [];
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push({
      text: message.text(), url: message.location().url,
    });
  });
  page.on('pageerror', (error) => pageErrors.push(error.message));
  const catalog = () => JSON.parse(execFileSync(python, ['-c', [
    'import json, sys',
    'from jimu.control_plane import AssetLibrary',
    'print(json.dumps([a.model_dump(mode="json") for a in AssetLibrary(sys.argv[1]).capability_catalog() if a.asset_id == sys.argv[2]]))',
  ].join('\n'), db, name], {
    cwd: root, env: { ...process.env, PYTHONPATH: join(root, 'src') }, encoding: 'utf8',
  }));
  const initial = catalog();
  const original = initial.find((asset) => asset.lifecycle_status === 'published');
  assert.ok(original);
  const requests = [];
  let held;
  await page.route('**' + path, async (route) => {
    assert.equal(route.request().method(), 'POST');
    const current = held;
    assert.ok(current, 'save request must be armed');
    requests.push(route.request().postDataJSON());
    current.seen.resolve(requests.at(-1));
    await current.forward.promise;
    const response = await route.fetch({ maxRetries: 0 });
    current.backend.resolve({ status: response.status(), body: await response.json() });
    await current.deliver.promise;
    await route.fulfill({ response });
  });
  const button = (label, scope = page) => scope.getByRole('button', { name: label, exact: true });
  const crumbs = page.getByRole('navigation', { name: '面包屑' });
  const nav = page.getByRole('navigation', { name: '主导航' });
  const leave = page.getByRole('dialog', { name: '离开规则编辑？' });
  const title = page.getByRole('heading', { level: 1 });
  const input = page.getByLabel('规则名称');
  const ready = () => page.getByText('AST 校验通过', { exact: true }).waitFor();
  const revisions = page.locator('.task-row[data-origin=revision] button');
  const settle = () => page.evaluate(() => new Promise((done) =>
    requestAnimationFrame(() => requestAnimationFrame(done))));
  const capture = async (label) => {
    await settle();
    const geometry = await page.evaluate(() => ({
      width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth,
      heading: document.querySelector('main h1').innerText,
    }));
    assert.ok(geometry.scrollWidth <= geometry.width);
    await page.screenshot({ path: join(out, label + '_' + viewport.width + '.png'), animations: 'disabled' });
    return geometry;
  };

  async function checkBlocked(expectedName, requestCount) {
    const pending = button('保存中…');
    assert.equal(await pending.isDisabled(), true);
    await pending.evaluate((element) => element.click());
    await button('待装配清单', crumbs).click();
    await button('工作台', crumbs).click();
    await button('规则试算', nav).click();
    assert.equal(await leave.count(), 0);
    assert.equal(await input.inputValue(), expectedName);
    assert.equal(await input.isDisabled(), true);
    assert.equal(requests.length, requestCount);
  }

  async function startSave() {
    await ready();
    held = { seen: deferred(), forward: deferred(), backend: deferred(), deliver: deferred() };
    await button('保存新修订').click();
    return await held.seen.promise;
  }

  try {
    await page.goto(base);
    await button('算法工作台', nav).click();
    await page.locator('.task-row[data-origin=draft]').waitFor();
    await page.getByLabel('已发布规则').selectOption(JSON.stringify([name, original.version, original.content_hash]));
    await button('发起修订').click();
    await revisions.click();
    await input.fill('未提交的修改');
    await ready();
    await button('待装配清单', crumbs).click();
    await button('丢弃并离开', leave).click();
    assert.equal(await title.innerText(), '算法工作台 · 待装配清单');
    assert.equal(requests.length, 0);
    const discarded = catalog();
    assert.deepEqual(discarded, initial);

    await revisions.click();
    const saveName = '保存待定 · 正常回包';
    await input.fill(saveName);
    const request = await startSave();
    await checkBlocked(saveName, 1);
    assert.deepEqual(catalog(), initial);
    const pendingPage = await capture('01_pending');
    held.forward.resolve();
    const success = await held.backend.promise;
    assert.equal(success.status, 200);
    const afterCommit = catalog();
    assert.deepEqual(afterCommit.find((asset) => asset.version === original.version), original);
    assert.deepEqual(afterCommit.find((asset) => asset.version === success.body.version), success.body);
    assert.equal(afterCommit.length, initial.length + 1);
    await checkBlocked(saveName, 1);
    const latePage = await capture('02_receipt_held');
    held.deliver.resolve();
    await page.getByText(/已保存 person_visible_no_mask@/).waitFor();
    assert.equal(await title.innerText(), saveName);
    await button('待装配清单', crumbs).click();
    assert.equal(await title.innerText(), '算法工作台 · 待装配清单');
    await button('规则试算', nav).click();
    await settle();
    assert.equal(await title.innerText(), '规则试算');
    const afterNavigation = await capture('03_after_navigation');

    // The catalog in the editor cannot see a version inserted after mounting.
    // Use the real API to create this competing revision before the held save.
    await button('算法工作台', nav).click();
    await page.locator('.task-row').filter({ hasText: saveName }).getByRole('button').click();
    const rejectedName = '失败后仍可编辑';
    await input.fill(rejectedName);
    const rejectedRequest = await startSave();
    await checkBlocked(rejectedName, 2);
    const competingDraft = structuredClone(rejectedRequest.draft);
    competingDraft.rule.name = '独立竞争写入';
    competingDraft.rule.ast_definition.root.left.operator = 'or';
    const post = async (route, body) => {
      const response = await fetch(apiUrl + route, { method: 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      return { status: response.status, body: await response.json() };
    };
    const preview = await post('/api/v1/rules/drafts/check', competingDraft);
    assert.equal(preview.status, 200);
    assert.deepEqual(preview.body.errors, []);
    const competitor = await post(path, { draft: competingDraft, checked_ref: preview.body.rule_ref });
    assert.equal(competitor.status, 200);
    const beforeRejectedWrite = catalog();
    assert.equal(beforeRejectedWrite.length, afterCommit.length + 1);
    held.forward.resolve();
    const rejected = await held.backend.promise;
    assert.equal(rejected.status, 422);
    assert.deepEqual(catalog(), beforeRejectedWrite);
    held.deliver.resolve();
    await page.getByRole('alert').filter({ hasText: '未能确认保存结果，修改仍保留。' }).waitFor();
    assert.equal(await input.inputValue(), rejectedName);
    assert.equal(await input.isEnabled(), true);
    assert.equal(await button('保存新修订').isEnabled(), true);
    const failedPage = await capture('04_failure_editable');
    await input.fill('失败后继续编辑');
    await ready();
    await button('待装配清单', crumbs).click();
    await button('丢弃并离开', leave).click();
    assert.equal(await title.innerText(), '算法工作台 · 待装配清单');
    const final = catalog();
    assert.deepEqual(final, beforeRejectedWrite);
    assert.equal(requests.length, 2);
    assert.deepEqual(pageErrors, []);
    const expectedHTTP = consoleErrors.filter((error) =>
      error.url.endsWith(path) && /Failed to load resource.*422/.test(error.text));
    assert.deepEqual(consoleErrors, expectedHTTP, 'unexpected browser console errors');
    assert.ok(expectedHTTP.length <= 1);
    return { viewport, pendingPage, latePage, afterNavigation, failedPage, finalPage: await title.innerText(),
      requests, initial, discarded, afterCommit, beforeRejectedWrite, final, success, request, rejected,
      rejectedRequest, competitor, expectedHTTP, consoleErrors, pageErrors };
  } finally {
    held?.forward.resolve();
    held?.deliver.resolve();
    await page.close();
  }
}
