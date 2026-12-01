import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { gzipSync } from 'node:zlib';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.JIMU_PLAYWRIGHT || 'playwright');
const address = process.env.JIMU_REVIEW_URL || 'http://127.0.0.1:15179';
const output = process.env.JIMU_REVIEW_OUTPUT || 'artifacts/prompt_refactor_review';
const questionId = 'parking_boundary_review';
const enumValues = ['遮挡"左侧"', '横跨\n可见边界', '未见边界'].sort();
const obsolete = ['观察什么', '怎么看', 'N04 会随任务提示词读取'];
const path = (name) => '/api/v1/' + name;
const browser = await chromium.launch({ headless: true });
const evidence = { browser: browser.version(), address, viewports: {} };

function chars(text) { return Array.from(text).length; }
function ref(asset) {
  return { asset_id: asset.question_id, version: asset.version, content_hash: asset.content_hash };
}

async function post(page, endpoint, body, status = 200) {
  const response = await page.request.post(path(endpoint), { data: body });
  assert.equal(response.status(), status, await response.text());
  return response.json();
}

async function get(page, endpoint) {
  const response = await page.request.get(path(endpoint));
  assert.ok(response.ok(), await response.text());
  return response.json();
}

async function responseTo(page, endpoint, action) {
  const pending = page.waitForResponse((response) =>
    new URL(response.url()).pathname === path(endpoint) && response.request().method() === 'POST');
  await action();
  const response = await pending;
  assert.equal(response.status(), 200, await response.text());
  return response.json();
}

async function capture(page, target, destination, name) {
  await target.waitFor();
  await target.scrollIntoViewIfNeeded();
  const geometry = await target.evaluate((element) => {
    const box = element.getBoundingClientRect();
    return { x: box.left, y: box.top, right: box.right, bottom: box.bottom,
      width: innerWidth, height: innerHeight, documentWidth: document.documentElement.scrollWidth };
  });
  assert.ok(geometry.x >= 0 && geometry.right <= geometry.width + 1, JSON.stringify(geometry));
  assert.ok(geometry.y >= 0 && geometry.bottom <= geometry.height + 1, JSON.stringify(geometry));
  assert.ok(geometry.documentWidth <= geometry.width, JSON.stringify(geometry));
  await page.screenshot({ path: join(destination, name + '.png'), animations: 'disabled' });
  const visible = await target.innerText();
  await writeFile(join(destination, name + '.html.gz'), gzipSync(await target.evaluate((el) => el.outerHTML)));
  return { geometry, visible };
}

try {
  for (const [width, height] of [[1440, 900], [1280, 800]]) {
    const context = await browser.newContext({ viewport: { width, height }, baseURL: address });
    const page = await context.newPage();
    const key = width + 'x' + height;
    const dir = join(output, key);
    await mkdir(dir, { recursive: true });
    const record = { http: [], errors: [] };
    evidence.viewports[key] = record;
    page.on('pageerror', (error) => record.errors.push(String(error)));
    page.on('response', (response) => {
      const url = new URL(response.url());
      if (url.pathname.startsWith('/api/')) {
        record.http.push({ path: url.pathname, status: response.status(), method: response.request().method() });
      }
    });
    await page.goto(address, { waitUntil: 'networkidle' });
    const nav = page.getByRole('navigation', { name: '主导航' });
    const go = (name) => nav.getByRole('button', { name, exact: true }).click();
    const button = (name) => page.getByRole('button', { name, exact: true });
    const catalog = await get(page, 'capabilities');
    const questions = catalog.filter((row) => row.asset_type === 'question');
    const published = questions.find((row) => row.question_id === questionId && row.version === '1');
    const draft = questions.find((row) => row.question_id === questionId && row.version === '2');
    const exactPublished = ref(published);
    const exactDraft = ref(draft);

    await go('能力中心');
    const list = page.getByRole('region', { name: '资产目录' });
    const rows = list.locator('.asset-row');
    await rows.first().waitFor();
    assert.equal(await rows.count(), new Set(questions.map(({ question_id }) => question_id)).size);
    const row = rows.filter({ hasText: questionId });
    assert.equal(await row.count(), 1);
    record.questionRows = await rows.count();
    await page.locator("article.detail .snippet-text:visible").first().waitFor();
    const preview = await responseTo(page, 'capabilities/observation-preview', () => row.click());
    const detail = page.locator('article.detail');
    const tablist = detail.getByRole('tablist');
    const model = tablist.getByRole('tab', { name: '模型接收片段' });
    const contract = tablist.getByRole('tab', { name: '平台资产契约' });
    const snippet = detail.getByRole('tabpanel', { name: '模型接收片段' }).locator('pre');
    await snippet.waitFor();
    assert.deepEqual(preview.contract.ref, exactPublished);
    assert.equal(await snippet.textContent(), preview.snippet.text);
    assert.equal(preview.snippet.character_count, chars(preview.snippet.text));
    assert.equal(preview.snippet.count_unit, 'unicode_code_points');
    for (const forbidden of [questionId, published.name, 'internal_only', 'required', 'structured_prompt']) {
      assert.ok(!preview.snippet.text.includes(forbidden), forbidden);
    }
    assert.deepEqual(preview.snippet.lines.find((field) => field.field_key === 'boundary_visibility').enum_values, enumValues);
    assert.ok(!preview.snippet.lines.find((field) => field.field_key === 'boundary_visibility').text.includes('status=unknown'));
    const values = detail.locator('.observation-card .enum-chip > span');
    assert.deepEqual((await values.allTextContents()).sort(), enumValues);
    assert.equal(await values.filter({ hasText: '横跨' }).evaluate((element) => getComputedStyle(element).whiteSpace), 'pre-wrap');
    const detailText = await detail.innerText();
    for (const text of [...obsolete, '遮挡\\"左侧\\"', '横跨\\n可见边界']) assert.ok(!detailText.includes(text), text);
    assert.ok(detailText.includes('仅平台管理标识'));
    assert.ok(detailText.includes('→ 发送给模型'));
    assert.ok(detailText.includes('→ 生成模型取值 · 平台回包校验'));
    record.observation = await capture(page, detail, dir, '01-observation');
    await model.focus();
    await model.press('ArrowRight');
    assert.equal(await contract.getAttribute('aria-selected'), 'true');
    const contractPanel = detail.getByRole('tabpanel', { name: '平台资产契约' });
    assert.ok((await contractPanel.innerText()).includes(questionId + '@1'));
    await contract.click();
    await model.click();

    const version = detail.getByRole('combobox', { name: '观察问题版本' });
    const versions = await version.locator('option').evaluateAll((options) => options.map((item) => item.value));
    const draftVersion = versions.find((item) => JSON.parse(item)[2] === '2');
    const draftReply = await responseTo(page, 'capabilities/observation-preview', () => version.selectOption(draftVersion));
    assert.deepEqual(draftReply.contract.ref, exactDraft);
    const criterion = detail.getByRole('textbox', { name: '判据 1', exact: true });
    const counter = criterion.locator('..').locator('.snippet-count');
    await criterion.fill('😀'.repeat(120));
    assert.equal(await counter.innerText(), '120 字');
    await criterion.fill('😀'.repeat(121));
    assert.match(await counter.innerText(), /121 字.*超过 120 字/);
    const extra = '引号"仍保留"\n第二行';
    await detail.getByRole('textbox', { name: '新增合法值' }).fill(extra);
    await detail.getByRole('button', { name: '添加合法值' }).click();
    assert.ok((await detail.locator('.enum-chip > span').allTextContents()).includes(extra));
    await detail.getByRole('button', { name: /移除合法值 引号/ }).click();
    assert.ok(!(await detail.locator('.enum-chip > span').allTextContents()).includes(extra));
    await snippet.filter({ hasText: "😀".repeat(121) }).waitFor();
    assert.ok((await snippet.textContent()).includes('😀'.repeat(121)));
    record.draftAssertions = { version: exactDraft, counts: [120, 121], addedAndRemoved: extra };
    assert.equal((await post(page, 'capabilities/observation-preview', { ref: exactDraft })).snippet.text, draftReply.snippet.text);

    await go('算法工作台');
    await button('一句话智能装配').click();
    const assembly = page.getByRole('region', { name: '观察问题草稿' });
    await assembly.locator('summary').filter({ hasText: questionId + '@2' }).click();
    const assemblySnippet = assembly.getByRole('tabpanel', { name: '模型接收片段' }).locator('pre');
    await assemblySnippet.waitFor();
    assert.equal(await assemblySnippet.textContent(), draftReply.snippet.text);
    record.assembly = await assembly.innerText();
    await page.getByRole('navigation', { name: '面包屑' }).getByRole('button', { name: '待装配清单' }).click();
    const ruleSelect = page.getByRole('combobox', { name: '已发布规则' });
    const ruleValue = await ruleSelect.locator('option').filter({ hasText: '独立停车线复核' }).getAttribute('value');
    await ruleSelect.selectOption(ruleValue);
    await button('发起修订').click();
    await button('继续装配 →').click();
    await button('精确依赖').click();
    const drawer = page.getByRole('dialog', { name: '精确依赖' });
    const compact = drawer.locator('.model-snippet.compact pre');
    await compact.waitFor();
    assert.equal(await compact.textContent(), preview.snippet.text);
    record.dependencies = await capture(page, drawer, dir, '02-dependencies');
    await drawer.getByRole('button', { name: '完成' }).click();

    await go('版本与影响');
    await button('丢弃并离开').click();
    const comparison = await responseTo(page, 'inspection/impact', async () => {
      await page.getByLabel('业务标识').selectOption(questionId);
    });
    const metric = page.locator('.inspection-prompt-metric');
    await metric.waitFor();
    const delta = draftReply.snippet.character_count - preview.snippet.character_count;
    assert.deepEqual(comparison.diff.before, exactPublished);
    assert.deepEqual(comparison.diff.after, exactDraft);
    assert.equal(comparison.observation_diff.after_character_count - comparison.observation_diff.before_character_count, delta);
    assert.ok(delta > 0);
    assert.ok((await metric.innerText()).includes('+' + delta + ' 字'));
    record.diff = await capture(page, page.locator('.inspection-split'), dir, '03-impact');

    await go('场景与发布');
    const scene = page.getByRole('region', { name: '场景列表' }).locator('article').filter({ hasText: '停车场 · 联合观察复核' });
    await scene.getByRole('button', { name: '进入场景' }).click();
    const compiled = await responseTo(page, 'scenes/compile', () => button('提交编译出包').click());
    assert.equal(compiled.compile_status, 'succeeded');
    const read = await post(page, 'scenes/read', { ref: compiled.bundle.source_snapshot_ref });
    assert.equal(read.observation_previews.length, 1);
    const [joint] = read.observation_previews;
    assert.equal(joint.bundle_hash, compiled.bundle.bundle_hash);
    assert.equal(joint.count_unit, 'unicode_code_points');
    assert.equal(joint.question_groups.length, 2);
    assert.equal(compiled.bundle.n04_plan.question_catalog.entries.length, 2);
    assert.equal(compiled.bundle.rules.length, 3);
    assert.deepEqual(joint.question_groups.map(({ question_ref }) => question_ref),
      compiled.bundle.n04_plan.question_catalog.entries.map(({ question_ref }) => question_ref));
    const collision = joint.question_groups.map(({ first_line, line_count }) => joint.lines
      .slice(first_line, first_line + line_count).filter(({ field_key }) => field_key === 'outside_marked_bay').length);
    assert.deepEqual(collision, [1, 1]);
    assert.equal(joint.character_count, chars([joint.system_prompt, ...joint.lines.map((line) => line.text)].join('\n')));
    for (const forbidden of [questionId, exactPublished.content_hash, 'output_fields', 'structured_prompt', 'internal_only']) {
      assert.ok(!joint.lines.some((line) => line.text.includes(forbidden)), forbidden);
      assert.ok(!joint.system_prompt.includes(forbidden), forbidden);
    }
    const jointRegion = page.getByRole('region', { name: 'N04 联合载荷预览' });
    await jointRegion.waitFor();
    const instructions = jointRegion.locator('summary').filter({ hasText: '全局指令' });
    assert.equal(await instructions.count(), 1);
    await instructions.click();
    const flat = jointRegion.getByLabel('多题合并平铺');
    assert.equal(await flat.textContent(), joint.lines.map((line) => line.text).join('\n'));
    assert.equal((await jointRegion.innerText()).split(joint.system_prompt).length - 1, 1);
    record.scene = await capture(page, jointRegion, dir, '04-scene');
    record.api = { preview, draft: draftReply, impact: comparison.observation_diff, joint };
    assert.deepEqual(record.errors, []);
    await context.close();
    console.log(key + ' passed');
  }
} finally {
  await writeFile(join(output, 'dom-api.json'), JSON.stringify(evidence, null, 2) + '\n');
  await browser.close();
}
