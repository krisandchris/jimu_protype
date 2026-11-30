import assert from 'node:assert/strict';
import { readFile, rename, writeFile } from 'node:fs/promises';
import { join } from 'node:path';

const aName = '回包等待甲';
const aId = 'review_write_race';
const bName = '非机动车停放巡检';
const bId = 'nonmotor_parking';
const prefix = '/api/v1/scenes/';
const pathIs = (route, path) => new URL(route).pathname === prefix + path;

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

// Let FastAPI finish the original request and retain its exact response at Chromium's boundary.
async function holdNext(page, path, matches) {
  const arrived = deferred();
  const resume = deferred();
  let used = false;
  await page.route((url) => pathIs(url, path), async (route) => {
    const body = route.request().postDataJSON();
    if (used || !matches(body)) return route.fallback();
    used = true;
    try {
      const response = await route.fetch();
      const raw = await response.text();
      arrived.resolve({ body, status: response.status(), raw, json: JSON.parse(raw) });
      await resume.promise;
      await route.fulfill({ response, body: raw });
    } catch (err) { arrived.reject(err); }
  });
  return { arrived: arrived.promise, release: resume.resolve };
}

async function call(api, path, body) {
  const requestBody = body === undefined ? undefined : JSON.stringify(body);
  const method = body === undefined ? 'GET' : 'POST';
  const response = await fetch(new URL(path, api), {
    method, body: requestBody, signal: AbortSignal.timeout(15_000),
    headers: body === undefined ? {} : { 'content-type': 'application/json' },
  });
  const raw = await response.text();
  return { path, method, requestBody, status: response.status, responseHeaders: Object.fromEntries(response.headers), raw, json: JSON.parse(raw) };
}

async function replace(path, raw) {
  const temp = path + '.next';
  await writeFile(temp, raw);
  await rename(temp, path);
}

export async function sceneNavigationRegression({
  browser, url, api, viewport, data, db, database, capture, diagnostics, captureTraffic, stable, write,
}) {
  const page = await browser.newPage({ viewport });
  const errors = diagnostics(page);
  const traffic = captureTraffic(page);
  const holds = [];
  const record = { width: viewport.width, states: {}, errors };
  const post = (path, body) => call(api, prefix + path, body);
  const remember = async (path, predicate) => {
    const hold = await holdNext(page, path, predicate);
    holds.push(hold);
    return hold;
  };
  const button = (name) => page.getByRole('button', { exact: true, name });
  const step = page.getByRole('navigation', { name: '发布向导' });
  const crumb = page.getByRole('navigation', { name: '面包屑' });
  const list = page.getByRole('region', { name: '场景列表' });
  const row = (title) => list.locator('article').filter({ has: page.getByRole('heading', { name: title, exact: true }) });
  const visibleTitle = (name) => page.getByRole('heading', { level: 1, exact: true, name });
  const open = async (name) => {
    await row(name).getByRole('button', { name: '进入场景' }).click();
    await visibleTitle(name).waitFor();
    await stable(page);
  };
  const leave = () => crumb.getByRole('button', { name: '场景列表' }).click();
  const snap = async (name) => {
    const key = name + '_' + viewport.width;
    await capture(page, key, record.states, 'r1', true);
    return record.states[key];
  };
  const refMatch = (body) => body.ref.asset_id === aId;
  const deliver = async (hold, path) => {
    const pending = page.waitForResponse((response) => pathIs(response.url(), path)
      && (path === 'publish' || refMatch(response.request().postDataJSON())));
    hold.release();
    const response = await pending;
    assert.equal(response.status(), 200);
    await response.finished();
    await stable(page);
  };
  const assertUnchanged = (before, after) => {
    assert.deepEqual({ title: after.title, crumb: after.crumb, content: after.content },
      { title: before.title, crumb: before.crumb, content: before.content });
    assert.equal(after.title, bName);
    assert.match(after.crumb, new RegExp(bId + '@1'));
  };

  try {
    await page.goto(url);
    await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '场景与发布' }).click();
    await row(bName).waitFor();
    const initial = await call(api, '/api/v1/scenes');
    const base = initial.json.find((item) => item.ref.asset_id === 'synthetic_person_mask_visual').ref;
    const b = initial.json.find((item) => item.ref.asset_id === bId).ref;
    record.bBefore = await post('read', { ref: b });
    record.before = await database(db);
    await button('新建巡检场景').click();
    await page.getByLabel('场景名称').fill(aName);
    await page.getByLabel('场景标识').fill(aId);
    await page.getByLabel('策略来源快照').selectOption(JSON.stringify([base.asset_id, base.version, base.content_hash]));
    await button('进入发布向导').click();
    await button('查看清单').click();
    await button('执行双门禁校验').click();
    await step.getByRole('button', { name: '4. 锁定快照' }).click();

    const heldPublish = await remember('publish', (body) => JSON.parse(body.snapshot_json).release.scenario_id === aId);
    await button('确认锁定发布').click();
    record.heldPublish = await heldPublish.arrived;
    assert.equal(record.heldPublish.status, 200);
    const a = record.heldPublish.json.ref;
    assert.equal(a.asset_id, aId);
    record.duringPublish = await database(db);
    assert.equal(record.duringPublish.releases.length, record.before.releases.length + 1);
    assert.equal(record.duringPublish.release_edges.length, record.before.release_edges.length + 6);
    assert.deepEqual(record.duringPublish.bundles, record.before.bundles);
    await leave();
    assert.equal(await row(aName).getByRole('button', { name: '进入草稿' }).isDisabled(), true);
    await open(bName);
    const beforePublish = await snap('publish-b-before');
    await deliver(heldPublish, 'publish');
    assertUnchanged(beforePublish, await snap('publish-b-after'));
    await leave();
    assert.equal(await row(aName).getByRole('button', { name: '进入草稿' }).count(), 0);
    assert.equal(await row(aName).getByRole('button', { name: '进入场景' }).count(), 1);
    await open(aName);

    const heldCompile = await remember('compile', refMatch);
    const heldRead = await remember('read', refMatch);
    await button('提交编译出包').click();
    record.heldCompile = await heldCompile.arrived;
    const bundle = record.heldCompile.json.bundle;
    assert.equal(record.heldCompile.status, 200);
    assert.deepEqual(bundle.source_snapshot_ref, a);
    await leave();
    await open(bName);
    const beforeCompile = await snap('compile-b-before');
    await deliver(heldCompile, 'compile');
    record.heldRead = await heldRead.arrived;
    assert.equal(record.heldRead.status, 200);
    assert.deepEqual(record.heldRead.json.bundles, [bundle]);
    assertUnchanged(beforeCompile, await snap('compile-b-after-compile'));
    await deliver(heldRead, 'read');
    assertUnchanged(beforeCompile, await snap('compile-b-after-exact-read'));
    record.bAfter = await post('read', { ref: b });
    assert.deepEqual(record.bAfter.json, record.bBefore.json);

    await leave();
    await open(aName);
    await page.getByText(bundle.bundle_hash, { exact: true }).waitFor();
    const sameRead = await remember('read', refMatch);
    await button('提交编译出包').click();
    record.heldPreviousInstance = await sameRead.arrived;
    assert.deepEqual(record.heldPreviousInstance.json.bundles, [bundle]);
    await leave();
    // A second real compiler profile distinguishes a fresh read from the older held response.
    const configPath = join(data, 'engineering.json');
    const original = await readFile(configPath);
    const config = JSON.parse(original);
    config.compiler_version = 'M2.2/1';
    delete config.graph_settings;
    await replace(configPath, JSON.stringify(config));
    try { record.secondProfile = await post('compile', { ref: a }); }
    finally { await replace(configPath, original); }
    assert.equal(record.secondProfile.status, 200, record.secondProfile.raw);
    const newer = record.secondProfile.json.bundle;
    assert.deepEqual(newer.source_snapshot_ref, a);
    assert.notEqual(newer.bundle_hash, bundle.bundle_hash);
    await open(aName);
    await page.getByText(newer.bundle_hash, { exact: true }).waitFor();
    assert.equal(await button('正在编译并回读…').isDisabled(), true);
    await snap('same-a-reopened');
    await deliver(sameRead, 'read');
    await page.locator('button:enabled').filter({ hasText: '提交编译出包' }).waitFor();
    await page.getByText(newer.bundle_hash, { exact: true }).waitFor();
    await page.getByText(bundle.bundle_hash, { exact: true }).waitFor();
    assert.equal(await page.locator('.validation-receipt').count(), 2);
    await snap('same-a-after-old-read');

    record.final = await database(db);
    const persisted = record.final.bundles.filter((row) => row.source_snapshot_ref.asset_id === aId);
    assert.deepEqual(persisted.map((row) => row.bundle_hash).sort(), [bundle.bundle_hash, newer.bundle_hash].sort());
    assert.deepEqual(record.final.releases, record.duringPublish.releases);
    assert.deepEqual(record.final.release_edges, record.duringPublish.release_edges);
    record.browserTraffic = await traffic();
    for (const [path, count] of [['publish', 1], ['compile', 2], ['read', 7]]) {
      assert.equal(record.browserTraffic.filter((row) => pathIs(row.url, path)).length, count, path);
    }
    assert.deepEqual(errors, { console: [], pageerror: [], requestfailed: [] });
  } finally {
    for (const hold of holds) hold.release();
    await write('r1-' + viewport.width + '.json', record);
    await page.close();
  }
}

export async function sceneConflictRegression({ api, viewport, data, db, database, deprecateQuestion, write }) {
  const report = {};
  const post = (path, body) => call(api, prefix + path, body);
  try {
    const scenes = (await call(api, '/api/v1/scenes')).json;
    const base = scenes.find((item) => item.ref.asset_id === 'synthetic_person_mask_visual');
    const parking = scenes.find((item) => item.ref.asset_id === bId);
    const body = {
      scenario_id: 'typed_conflict', version: '1', name: '首份签发',
      base_ref: base.ref, categories: base.release.categories,
      active_category_ids: base.release.active_category_ids,
    };
    report.first = await post('candidate', body);
    report.second = await post('candidate', {
      ...body, name: '同版本异内容',
      categories: [...body.categories, parking.release.categories.find((row) => row.category_id === 'outside_marked_bay')],
    });
    const first = { snapshot_json: report.first.json.snapshot_json };
    const second = { snapshot_json: report.second.json.snapshot_json };
    assert.notEqual(report.first.json.snapshot.release.content_hash, report.second.json.snapshot.release.content_hash);
    report.firstGate = await post('gate', first);
    report.secondGate = await post('gate', second);
    assert.ok(report.firstGate.json.ready && report.secondGate.json.ready);
    report.accepted = await post('publish', first);
    assert.equal(report.accepted.status, 200);
    report.beforeConflict = await database(db);
    report.conflict = await post('publish', second);
    assert.equal(report.conflict.status, 409);
    assert.deepEqual(report.conflict.json.detail, { kind: 'library_conflict', code: 'revision_conflict' });
    report.repost = await post('publish', first);
    report.read = await post('read', { ref: report.accepted.json.ref });
    assert.deepEqual(report.repost.json, report.accepted.json);
    assert.deepEqual(report.read.json, report.accepted.json);
    report.afterConflict = await database(db);
    assert.deepEqual(report.afterConflict, report.beforeConflict);

    const stale = await post('candidate', { ...body, scenario_id: 'typed_stale_question' });
    const pending = { snapshot_json: stale.json.snapshot_json };
    report.staleGate = await post('gate', pending);
    assert.ok(report.staleGate.json.ready);
    const question = base.release.question_refs[0];
    deprecateQuestion(db, question);
    report.beforeSnapshotRejection = await database(db);
    report.snapshotRejected = await post('publish', pending);
    assert.equal(report.snapshotRejected.status, 409);
    assert.equal(report.snapshotRejected.json.detail.kind, 'snapshot_rejected');
    assert.ok(report.snapshotRejected.json.detail.issues.some((issue) =>
      issue.code === 'lifecycle_not_published' && issue.reference.content_hash === question.content_hash));
    const evidencePath = join(data, 'evaluation.json');
    const original = await readFile(evidencePath);
    await replace(evidencePath, await readFile(join(data, 'reports.no-mask-v1.json')));
    try { report.gateRejected = await post('publish', pending); }
    finally { await replace(evidencePath, original); }
    assert.equal(report.gateRejected.status, 409);
    assert.equal(report.gateRejected.json.detail.kind, 'gate_rejected');
    assert.equal(report.gateRejected.json.detail.gate.offline[0].status, 'missing');
    report.afterRejections = await database(db);
    assert.deepEqual(report.afterRejections, report.beforeSnapshotRejection);

    const { json: openapi } = await call(api, '/openapi.json');
    const schema = openapi.paths[prefix + 'publish'].post.responses['409'].content['application/json'].schema;
    assert.equal(schema.$ref, '#/components/schemas/ScenePublishConflict');
    const detail = openapi.components.schemas.ScenePublishConflict.properties.detail;
    assert.equal(detail.discriminator.propertyName, 'kind');
    report.openapi = { schema, detail, variants: {} };
    for (const kind of ['library_conflict', 'snapshot_rejected', 'gate_rejected']) {
      const ref = detail.discriminator.mapping[kind];
      const variant = openapi.components.schemas[ref.split('/').at(-1)];
      assert.ok(variant.required.includes('kind'));
      assert.equal(variant.properties.kind.const, kind);
      report.openapi.variants[kind] = variant;
    }
  } finally {
    await write('r2-' + viewport.width + '.json', report);
  }
}
