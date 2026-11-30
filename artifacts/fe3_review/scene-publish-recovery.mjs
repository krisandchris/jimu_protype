import assert from 'node:assert/strict';
import { readFile, rename, writeFile } from 'node:fs/promises';
import { join } from 'node:path';

const route = '/api/v1/scenes/';
const makePath = (name) => (url) => new URL(url).pathname === route + name;

async function swap(file, bytes) {
  await writeFile(file + '.next', bytes);
  await rename(file + '.next', file);
}

async function apiPost(api, name, body) {
  const response = await fetch(api + route + name, {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body), signal: AbortSignal.timeout(15000),
  });
  return { status: response.status, request: body, body: await response.json() };
}

export async function scenePublishRecovery({
  browser, url, api, viewport, data, db, database, capture, diagnostics,
  captureTraffic, stable, write, deprecateQuestion,
}) {
  const resp = await fetch(api + '/api/v1/scenes', { signal: AbortSignal.timeout(15000) });
  assert.equal(resp.status, 200);
  const base = (await resp.json()).find((row) => row.ref.asset_id === 'synthetic_person_mask_visual');
  const evidencePath = join(data, 'evaluation.json');
  const originalEvidence = await readFile(evidencePath);
  const results = {};

  try {
    for (const [kind, title] of [
      ['gate_rejected', '门禁拒绝复核'], ['library_conflict', '版本占用复核'], ['snapshot_rejected', '事务结构复核'],
    ]) {
      const page = await browser.newPage({ viewport });
      const errors = diagnostics(page);
      const traffic = captureTraffic(page);
      const record = results[kind] = { states: {}, errors, actions: [] };
      let completed = false;
      const button = (name) => page.getByRole('button', { name, exact: true });
      const step4 = button('4. 锁定快照');
      const advance = button('前往锁定发布快照');
      const confirm = button('确认锁定发布');
      const alert = page.getByRole('alert').filter({ hasText: kind === 'gate_rejected' ? 'HTTP 409' : kind });
      const id = 'r3_' + kind;
      let browserWrites = 0;
      let gateChecks = 0;
      page.on('request', (request) => {
        if (request.method() !== 'POST') return;
        if (makePath('publish')(request.url())) browserWrites++;
        if (makePath('gate')(request.url())) gateChecks++;
      });

      const send = async (name, act, status = 200) => {
        const pending = page.waitForResponse((response) =>
          makePath(name)(response.url()) && response.request().method() === 'POST');
        await act();
        const response = await pending;
        const raw = await response.text();
        assert.equal(response.status(), status, raw);
        return { request: response.request().postDataJSON(), status, raw, body: JSON.parse(raw) };
      };
      const step1 = () => button('1. 选入规则与版本').click();
      const shot = (label) => capture(page, kind + '-' + label + '_' + viewport.width, record.states, 'r3', true);
      const expectBlocked = async (when) => {
        await alert.waitFor();
        await page.getByText('正在核对服务端回执…', { exact: true }).waitFor({ state: 'hidden' });
        assert.equal(await step4.isDisabled(), true);
        assert.equal(await advance.isDisabled(), true);
        assert.equal(await confirm.count(), 0);
        assert.equal(await page.getByText('两项门禁通过', { exact: true }).count(), 0);
        assert.equal(await page.getByRole('heading', { name: '门禁 A · 引用完整性 · 通过', exact: true }).count(), kind === 'gate_rejected' ? 1 : 0);
        // DOM clicks on both disabled buttons model attempts without forcing an enabled state.
        await step4.evaluate((node) => node.click());
        await advance.evaluate((node) => node.click());
        await stable(page);
        assert.equal(browserWrites, 1);
        record.actions.push({ when, browserWrites, gateChecks, step4Disabled: true, advanceDisabled: true, confirmCount: 0 });
      };

      try {
        await page.goto(url);
        await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '场景与发布' }).click();
        await button('新建巡检场景').click();
        await page.getByLabel('场景名称').fill(title);
        await page.getByLabel('场景标识').fill(id);
        await page.getByLabel('策略来源快照').selectOption(JSON.stringify([base.ref.asset_id, base.ref.version, base.ref.content_hash]));
        await button('进入发布向导').click();
        const candidate = record.candidate = await send('candidate', () => button('查看清单').click());
        record.ready = await send('gate', () => button('执行双门禁校验').click());
        assert.ok(record.ready.body.ready);
        await step4.click();

        if (kind === 'gate_rejected') {
          await swap(evidencePath, await readFile(join(data, 'reports.no-mask-v1.json')));
        } else if (kind === 'library_conflict') {
          const competitor = await apiPost(api, 'candidate', { ...candidate.request, name: '独立操作者已占用' });
          record.competitor = await apiPost(api, 'publish', { snapshot_json: competitor.body.snapshot_json });
          assert.equal(record.competitor.status, 200);
        } else {
          deprecateQuestion(db, base.release.question_refs[0]);
        }
        record.before = await database(db);
        record.rejected = await send('publish', () => confirm.click(), 409);
        assert.equal(record.rejected.body.detail.kind, kind);
        assert.equal(record.rejected.request.snapshot_json, record.ready.request.snapshot_json);
        await expectBlocked('transaction rejection');
        assert.equal(gateChecks, 1, 'submission rejection must issue no automatic preflight');
        await shot('blocked');
        const issue = record.rejected.body.detail.issues?.[0];
        if (kind === 'snapshot_rejected') {
          const question = base.release.question_refs[0];
          assert.equal(issue.code, 'lifecycle_not_published');
          assert.deepEqual(issue.reference, question);
          for (const value of [issue.code, issue.path, issue.detail, question.content_hash]) {
            assert.ok((await alert.innerText()).includes(value));
          }
        } else if (kind === 'library_conflict') {
          assert.equal(record.rejected.body.detail.code, 'revision_conflict');
          assert.match(await alert.innerText(), /revision_conflict/);
        }

        if (kind === 'gate_rejected') { completed = true; continue; }
        if (kind === 'snapshot_rejected') {
          // Re-deliver the exact genuine candidate response captured before the library update.
          // The subsequent gate response still comes directly from FastAPI.
          await page.route(makePath('candidate'), (intercepted) => {
            assert.deepEqual(intercepted.request().postDataJSON(), candidate.request);
            return intercepted.fulfill({ status: 200, contentType: 'application/json', body: candidate.raw });
          }, { times: 1 });
        }
        let observed;
        let release;
        const held = new Promise((resolve) => { observed = resolve; });
        const resumed = new Promise((resolve) => { release = resolve; });
        await page.route(makePath('gate'), async (intercepted) => {
          const reply = await intercepted.fetch();
          observed();
          await resumed;
          await intercepted.fulfill({ response: reply });
        }, { times: 1 });
        const pending = send('gate', () => button('重新核证').click());
        try {
          await Promise.race([held, pending]);
          assert.equal(await step4.isDisabled(), true);
        } finally { release(); }
        record.oldReady = await pending;
        assert.ok(record.oldReady.body.ready);
        assert.deepEqual(record.oldReady.request, record.ready.request);
        await expectBlocked('ready=true for the old body');
        await shot('old-ready-blocked');

        await step1();
        // Add another valid signed category, which is unrelated to the actual rejection.
        const unrelated = page.getByLabel('规则版本 outside_marked_bay');
        const value = await unrelated.locator('option').nth(1).getAttribute('value');
        assert.ok(value);
        await unrelated.selectOption(value);
        await send('candidate', () => button('查看清单').click());
        record.unrelated = await send('gate', () => button('执行双门禁校验').click());
        assert.equal(record.unrelated.body.ready, kind === 'library_conflict');
        assert.notEqual(record.unrelated.request.snapshot_json, record.ready.request.snapshot_json);
        await expectBlocked('unrelated edit');
        record.stillBlocked = await database(db);
        assert.deepEqual(record.stillBlocked, record.before);
        await shot('unrelated-blocked');

        await step1();
        if (kind === 'library_conflict') {
          await page.getByLabel('替换场景版本').fill('1');
          await button('改用版本').click();
          await page.getByText('这个场景版本已存在。请填写新的版本。', { exact: false }).waitFor();
          await page.getByLabel('替换场景版本').fill('2');
          await button('改用版本').click();
          await page.getByRole('navigation', { name: '面包屑' }).getByText(id + '@2', { exact: true }).waitFor();
        } else {
          const select = page.getByLabel('规则版本 visible_mask_absence');
          const v4 = await select.locator('option').evaluateAll((options) =>
            options.map((option) => option.value).find((option) => option && JSON.parse(option)[1] === '4'));
          assert.ok(v4);
          await select.selectOption(v4);
        }
        await send('candidate', () => button('查看清单').click());
        record.repaired = await send('gate', () => button('执行双门禁校验').click());
        assert.ok(record.repaired.body.ready);
        await advance.click();
        assert.equal(await alert.count(), 0);
        await shot('corrected-ready');
        record.accepted = await send('publish', () => confirm.click());
        assert.equal(record.accepted.body.ref.version, kind === 'library_conflict' ? '2' : '1');
        assert.equal(record.accepted.body.ref.asset_id, id);
        if (kind === 'snapshot_rejected') {
          assert.ok(record.accepted.body.snapshot.release.question_refs.some((ref) =>
            ref.asset_id === issue.reference.asset_id && ref.version === '2'));
          assert.ok(record.accepted.body.snapshot.release.question_refs.every((ref) =>
            ref.content_hash !== issue.reference.content_hash || ref.version !== issue.reference.version));
        }
        await page.locator('.validation-gate.passed').getByText('声明态快照已锁定').waitFor();
        record.read = await apiPost(api, 'read', { ref: record.accepted.body.ref });
        assert.deepEqual(record.read.body, record.accepted.body);
        await shot('recovered');
        record.afterRecovery = await database(db);
        assert.equal(record.afterRecovery.releases.length, record.before.releases.length + 1);
        assert.ok(record.before.release_edges.every((row) =>
          record.afterRecovery.release_edges.some((item) => JSON.stringify(row) === JSON.stringify(item))));
        assert.deepEqual(record.afterRecovery.bundles, record.before.bundles);
        completed = true;
      } finally {
        record.traffic = await traffic();
        if (kind === 'gate_rejected') {
          record.after = await database(db);
          await swap(evidencePath, originalEvidence);
          if (completed) assert.deepEqual(record.after, record.before);
        }
        await page.close();
        if (completed) {
          assert.equal(browserWrites, kind === 'gate_rejected' ? 1 : 2);
          assert.equal(errors.console.length, 1);
          assert.match(errors.console[0].text, /409/);
          assert.deepEqual(errors.pageerror, []);
          assert.deepEqual(errors.requestfailed, []);
        }
      }
    }
  } finally {
    await write('r3-' + viewport.width + '.json', results);
  }
}
