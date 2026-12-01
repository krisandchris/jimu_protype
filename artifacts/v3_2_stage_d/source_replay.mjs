import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const { chromium } = createRequire(process.env.JIMU_PLAYWRIGHT)('playwright');
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM });
const state = process.env.JIMU_STAGE_D_STATE;
const out = process.env.JIMU_STAGE_D_OUTPUT;
const product = 'http://127.0.0.1:24887';
const mode = process.argv[2];
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const observations = [];
const button = (scope, name) => scope.getByRole('button', { name, exact: true });

async function api(route, body, status = 200) {
  const response = await fetch(product + '/api/v1/' + route, {
    method: body === undefined ? 'GET' : 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json();
  assert.equal(response.status, status, JSON.stringify(data));
  observations.push({ route, request: body, status, response: data });
  return data;
}

async function show(ref) {
  const query = new URLSearchParams({ id: ref.asset_id, version: ref.version, hash: ref.content_hash });
  await page.goto(product + '/scenes?' + query);
  await button(page, '提交编译出包').waitFor();
}

async function activate(name) {
  await writeFile(join(state, 'active-engineering.json'), await readFile(join(state, name + '.json')));
}

async function record(name, node) {
  const viewport = await page.evaluate(() => {
    const main = document.querySelector('main');
    return { width: innerWidth, main: main.clientWidth, scroll: main.scrollWidth };
  });
  assert.equal(viewport.main, viewport.scroll);
  observations.push({ name, viewport, dom: await node.innerText() });
  await page.screenshot({ path: join(out, 'replay-' + name + '.png'), animations: 'disabled' });
}

try {
  if (mode === 'empty') {
    assert.deepEqual(await api('scenes'), []);
    assert.deepEqual(await api('scenes/drafts'), []);
    await page.goto(product + '/scenes');
    await button(page, '新建巡检场景').click();
    const dialog = page.getByRole('dialog', { name: '新建巡检场景' });
    await dialog.locator('[name="scenario_id"]').fill('empty-template-stage-d');
    await dialog.locator('[name="device_id"]').fill('operator-entered');
    await button(dialog, '创建场景').click();
    await page.getByText('场景资产库暂无已签发模板', { exact: false }).waitFor();
    assert.equal(await button(page, '查看清单').isDisabled(), true);
    assert.equal(await page.locator('.scene-node[open]').count(), 0);
    await record('empty-template', page.locator('main'));
    assert.deepEqual(await api('scenes/drafts'), [
      { scenario_id: 'empty-template-stage-d', device_id: 'operator-entered', version: '1' },
    ]);
    assert.deepEqual(await api('scenes'), []);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(product + '/scenes');
    const menu = button(page, '主导航');
    await menu.click();
    const navigation = page.getByRole('dialog', { name: '工作台导航' });
    await navigation.waitFor();
    await page.keyboard.press('Escape');
    assert.equal(await navigation.isVisible(), false);
    assert.equal(await menu.evaluate((element) => document.activeElement === element), true);
    await button(page, '新建巡检场景').click();
    await record('narrow-create', page.getByRole('dialog', { name: '新建巡检场景' }));
    await page.keyboard.press('Escape');
  } else {
    const all = await api('scenes');
    const registration = all.filter(({ ref }) => /^stage-d-\d+$/.test(ref.asset_id));
    assert.equal(registration.length, 3);
    for (const { ref, device_association } of registration) {
      const read = await api('scenes/read', { ref });
      assert.deepEqual(read.device_association, device_association);
      assert.deepEqual(read.device_association.release_ref, ref);
      assert.equal(read.bundles.length, 2);
    }
    assert.deepEqual(await api('scenes/drafts'), []);
    const installed = registration.find(({ ref }) => ref.asset_id === 'stage-d-1280');
    const read = await api('scenes/read', { ref: installed.ref });
    const compiled = read.bundles.find((row) => row.compiler_version === 'M3.1/2');
    await show(installed.ref);
    assert.equal(await page.getByLabel('编译 Bundle').inputValue(), '');
    await page.getByLabel('编译 Bundle').selectOption(compiled.bundle_hash);
    await page.getByText('宿主已绑定', { exact: false }).waitFor();
    await record('after-restart', page.locator('.scene-pipeline'));

    const locks = JSON.parse(await readFile(join(state, 'locks.json')));
    const maskDraft = {
      scenario_id: installed.ref.asset_id, version: '2', name: installed.ref.asset_id,
      base_ref: locks.mask_release, categories: read.snapshot.release.categories,
      active_category_ids: read.snapshot.release.active_category_ids,
    };
    const another = await api('scenes/candidate', maskDraft);
    const anotherRelease = await api('scenes/publish', {
      snapshot_json: another.snapshot_json, evaluation_reports: read.evaluation_lock.selections,
    });
    assert.equal(anotherRelease.ref.asset_id, installed.ref.asset_id);
    assert.equal(anotherRelease.ref.version, '2');
    assert.equal(anotherRelease.device_association, null);
    assert.deepEqual((await api('scenes/read', { ref: installed.ref })).device_association,
      installed.device_association);
    await api('scenes/drafts', { scenario_id: installed.ref.asset_id, device_id: 'second-device' }, 409);

    const parking = all.find(({ release }) => release.categories.some(({ rule_ref }) =>
      rule_ref.content_hash === locks.parking.target_ref.content_hash));
    const dataset_ref = JSON.parse(await readFile(join(state, 'parking-fixture-dataset.json')));
    const evaluation_reports = [];
    for (const { rule_ref } of parking.release.categories) {
      const { ref: report_ref } = await api('evaluation-reports', {
        selection: { kind: 'rule', target_ref: rule_ref, dataset_ref },
        metrics: [{ metric: 'precision', operator: 'gte', threshold: 1, enabled: true }],
      }, 201);
      evaluation_reports.push({ rule_ref, report_ref });
    }
    const { scenario_id, version } = await api('scenes/drafts', {
      scenario_id: 'stage-d-grounding-locks', device_id: 'controlled-grounding',
    }, 201);
    const candidate = await api('scenes/candidate', {
      scenario_id, version, name: scenario_id, base_ref: parking.ref,
      categories: parking.release.categories, active_category_ids: parking.release.active_category_ids,
    });
    const signed = await api('scenes/publish', {
      snapshot_json: candidate.snapshot_json,
      evaluation_reports,
    });
    const compiledGrounding = [];
    for (const version of ['1', '2']) {
      await activate('grounding-' + version);
      const { bundle } = await api('scenes/compile', { ref: signed.ref });
      compiledGrounding.push(bundle);
    }
    await show(signed.ref);
    assert.equal(await page.getByLabel('编译 Bundle').inputValue(), '');
    for (const [index, bundle] of compiledGrounding.entries()) {
      await page.getByLabel('编译 Bundle').selectOption(bundle.bundle_hash);
      await page.getByRole('heading', { name: 'CompiledBundle · M3.1/2' }).waitFor();
      const node = page.locator('.scene-node[data-node="n03"]');
      await node.locator('summary').first().click();
      await node.getByText(index === 0 ? '密集框提示语法' : '英文逗号分隔', { exact: false }).waitFor();
      assert.deepEqual(await node.getByRole('list', { name: '按锁定顺序的定位词' }).locator('li').allTextContents(),
        ['bicycle', 'electric bicycle']);
      await record('n03-lock-v' + (index + 1), node);
    }
    await activate('object-score');
    const { bundle: scored } = await api('scenes/compile', { ref: installed.ref });
    await show(installed.ref);
    assert.equal(await page.getByLabel('编译 Bundle').inputValue(), '');
    await page.getByLabel('编译 Bundle').selectOption(scored.bundle_hash);
    await page.getByRole('heading', { name: 'CompiledBundle · M3.1/2' }).waitFor();
    const judgment = page.locator('.scene-node[data-node="n06"]');
    await judgment.locator('summary').first().click();
    await judgment.getByText('已锁定对象–规则评分协议 · 跳过 Comparator').waitFor();
    await record('n06-object-protocol', judgment);
  }
} finally {
  await writeFile(join(out, 'replay-' + mode + '.json'), JSON.stringify(observations, null, 2) + '\n');
  await browser.close();
}
