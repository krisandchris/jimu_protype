import assert from 'node:assert/strict';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { gzipSync } from 'node:zlib';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.JIMU_PLAYWRIGHT || 'playwright');
const address = process.env.JIMU_REVIEW_URL || 'http://127.0.0.1:15182';
const output = process.env.JIMU_REVIEW_OUTPUT || 'artifacts/prompt_refactor_rework';
const questionId = 'parking_boundary_review';
const beforeGuide = '审核哨兵：先观察车轮下方的白线。';
const afterGuide = '审核哨兵：再观察车轮上方的白线。';
const draftGuide = '审核哨兵：观察车轮旁边的白线。';
const rawWire = JSON.parse(await readFile(join(output, 'offline-wire.json'), 'utf8'));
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
  assert.ok(geometry.y >= -1 && geometry.bottom <= geometry.height + 1, JSON.stringify(geometry));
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
    const exactPromptOnly = ref(questions.find((row) => row.question_id === questionId && row.version === '3'));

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
    const model = tablist.getByRole('tab', { name: '观察判据编排预览' });
    const contract = tablist.getByRole('tab', { name: '平台资产契约' });
    const snippet = detail.getByRole('tabpanel', { name: '观察判据编排预览' }).getByLabel('紧凑字段行');
    await snippet.waitFor();
    assert.deepEqual(preview.contract.ref, exactPublished);
    assert.equal(await snippet.textContent(), preview.snippet.lines.map(({ text }) => text).join('\n'));
    assert.equal(preview.snippet.text.split(beforeGuide).length - 1, 1);
    assert.equal(preview.snippet.text.split(published.observation_definition).length - 1, 1);
    assert.equal(preview.snippet.lines.find((row) => row.field_key === 'boundary_visibility').criterion_source, 'observation_definition');
    assert.ok(preview.snippet.text.includes('沿用题级观察定义'));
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
    assert.ok(detailText.includes('宿主输出字段声明'));
    assert.ok(detailText.includes('→ 生成模型取值 · 平台回包校验'));
    record.observation = await capture(page, detail.locator('.observation-task'), dir, '01-observation');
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
    await contract.click();
    await detail.locator('summary').filter({ hasText: '编辑草稿结构化提示词' }).click();
    const template = detail.getByRole('textbox', { name: '结构化提示词声明' });
    const draftOnly = await responseTo(page, 'capabilities/observation-preview', () => template.fill(JSON.stringify({
      ...draft.structured_prompt, task: draftGuide,
    })));
    assert.deepEqual(draftOnly.contract, draftReply.contract);
    assert.deepEqual(draftOnly.working_copy.baseline_ref, exactDraft);
    assert.equal(draftOnly.working_copy.output_fields, null);
    assert.equal(draftOnly.snippet.text.split(draftGuide).length - 1, 1);
    await model.click();
    await detail.locator('.observation-guidance pre').filter({ hasText: draftGuide }).waitFor();
    const criterion = detail.getByRole('textbox', { name: '判据 1', exact: true });
    const counter = criterion.locator('..').locator('.snippet-count');
    await criterion.fill('');
    assert.equal(await counter.innerText(), '0 字');
    await criterion.locator('..').getByText(/编排预览沿用题级观察定义/).waitFor();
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
    await contract.click();
    const work = detail.getByRole('region', { name: '未保存工作副本' });
    await work.waitFor();
    assert.ok((await work.innerText()).includes('基线引用'));
    await work.locator('summary').filter({ hasText: '未保存字段' }).click();
    assert.ok((await contractPanel.innerText()).includes('已保存资产契约'));
    record.workingCopy = await capture(page, contractPanel.locator('.snippet-contract'), dir, '05-working-copy');
    record.draftAssertions = { version: exactDraft, counts: [0, 120, 121], addedAndRemoved: extra, promptOnly: draftOnly };
    await model.click();
    assert.equal((await post(page, 'capabilities/observation-preview', { ref: exactDraft })).snippet.text, draftReply.snippet.text);

    await go('算法工作台');
    await button('一句话智能装配').click();
    const assembly = page.getByRole('region', { name: '观察问题草稿' });
    await assembly.locator('summary').filter({ hasText: questionId + '@2' }).click();
    const assemblySnippet = assembly.getByRole('tabpanel', { name: '观察判据编排预览' }).getByLabel('紧凑字段行');
    await assemblySnippet.waitFor();
    assert.equal(await assemblySnippet.textContent(), draftReply.snippet.lines.map(({ text }) => text).join('\n'));
    assert.ok((await assembly.innerText()).includes('单条 user 消息'));
    record.assembly = await assembly.innerText();
    await page.getByRole('navigation', { name: '面包屑' }).getByRole('button', { name: '待装配清单' }).click();
    const ruleSelect = page.getByRole('combobox', { name: '已发布规则' });
    const ruleValue = await ruleSelect.locator('option').filter({ hasText: '独立停车线复核' }).getAttribute('value');
    await ruleSelect.selectOption(ruleValue);
    await button('发起修订').click();
    await button('继续装配 →').click();
    await button('精确依赖').click();
    const drawer = page.getByRole('dialog', { name: '精确依赖' });
    const compact = drawer.getByLabel('紧凑字段行');
    await compact.waitFor();
    assert.equal(await compact.textContent(), preview.snippet.lines.map(({ text }) => text).join('\n'));
    assert.ok((await drawer.innerText()).includes('单条 user 消息'));
    record.dependencies = await capture(page, drawer, dir, '02-dependencies');
    await drawer.getByRole('button', { name: '完成' }).click();

    await go('版本与影响');
    await button('丢弃并离开').click();
    const comparison = await responseTo(page, 'inspection/impact', async () => {
      await page.getByLabel('业务标识').selectOption(questionId);
    });
    const metric = page.locator('.inspection-prompt-metric');
    await metric.waitFor();
    const delta = comparison.observation_diff.after_character_count - comparison.observation_diff.before_character_count;
    assert.deepEqual(comparison.diff.before, exactPublished);
    assert.deepEqual(comparison.diff.after, exactPromptOnly);
    assert.equal(comparison.observation_diff.after_character_count - comparison.observation_diff.before_character_count, delta);
    assert.equal(delta, 0);
    assert.ok((await metric.innerText()).includes('变化 0 字'));
    assert.ok(comparison.observation_diff.lines.includes('-' + beforeGuide));
    assert.ok(comparison.observation_diff.lines.includes('+' + afterGuide));
    await page.getByText('已保存结构化提示词有改动 · 查看行级差异').waitFor();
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
    assert.equal(joint.bundle_hash, rawWire.bundle_hash);
    assert.deepEqual(joint, rawWire.preview);
    assert.equal(joint.character_count, chars(joint.text));
    assert.equal(joint.text.split(beforeGuide).length - 1, 1);
    for (const forbidden of [questionId, exactPublished.content_hash, 'output_fields', 'structured_prompt', 'internal_only']) {
      assert.ok(!joint.lines.some((line) => line.text.includes(forbidden)), forbidden);
      assert.ok(!joint.system_prompt.includes(forbidden), forbidden);
    }
    const jointRegion = page.getByRole('region', { name: 'N04 观察判据编排预览' });
    await jointRegion.waitFor();
    const instructions = jointRegion.locator('summary').filter({ hasText: '全局指令' });
    assert.equal(await instructions.count(), 1);
    await instructions.click();
    assert.ok((await instructions.innerText()).includes('预览角色'));
    assert.ok((await jointRegion.innerText()).includes('单条 user 消息'));
    const flat = jointRegion.getByLabel('多题合并平铺');
    const blocks = await flat.locator('[data-preview-text]').allTextContents();
    assert.equal([joint.system_prompt, ...blocks].join('\n'), joint.text);
    const logicalFields = flat.locator('.joint-field');
    assert.equal(await logicalFields.count(), joint.lines.length);
    for (const [index, line] of joint.lines.entries()) {
      const row = logicalFields.nth(index);
      const owner = joint.question_groups.find(({ first_line, line_count }) =>
        index >= first_line && index < first_line + line_count).question_ref;
      assert.equal(await row.locator('pre').textContent(), line.text);
      assert.ok((await row.innerText()).includes('字段行 ' + (index + 1)));
      await row.getByRole('button', { name: '核对版本引用 ' + owner.asset_id }).click();
      const lock = page.getByRole('dialog', { name: '精确版本引用' });
      assert.ok((await lock.innerText()).includes(owner.content_hash));
      await lock.getByRole('button', { name: '关闭版本核对' }).click();
    }
    assert.equal((await jointRegion.innerText()).split(joint.system_prompt).length - 1, 1);
    const hostNotice = jointRegion.locator('.observation-host-notice');
    await hostNotice.locator('summary').click();
    const hostText = await hostNotice.innerText();
    for (const content of ['原图、标注图、宿主指令和 JSON', '题级观察定义', '完整结构化指引', '输出字段声明', '按配置选中的提示词资产', '本次命中的规则和目标']) {
      assert.ok(hostText.includes(content), content);
    }
    record.hostNotice = hostText;
    await hostNotice.locator('summary').click();
    await jointRegion.evaluate((element) => element.scrollIntoView({ block: 'center' }));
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
