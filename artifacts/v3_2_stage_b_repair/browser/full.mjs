import assert from 'node:assert/strict';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(process.env.JIMU_PLAYWRIGHT);
const { chromium } = require('playwright');
const prototypeUrl = process.env.JIMU_PROTOTYPE || 'http://127.0.0.1:23863/jimu_v3_2_workbench.html';
const productUrl = process.env.JIMU_PRODUCT || 'http://127.0.0.1:23862';
const output = fileURLToPath(new URL('.', import.meta.url));
const tailwind = await readFile(process.env.JIMU_TAILWIND);
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM, headless: true });
const results = { browser: browser.version(), environment: 'controlled isolated examples; no field systems', viewport: {} };
const button = (page, name) => page.getByRole('button', { name, exact: typeof name === 'string' });
const nav = (page, name) => button(page.getByRole('navigation', { name: '主导航' }), name);
const wait = (page, value) => page.getByText(value, { exact: typeof value === 'string' }).first().waitFor();
const completed = (page, path, method = 'POST') => page.waitForResponse((item) =>
  new URL(item.url()).pathname === path && item.request().method() === method);
const cap = '/api/v1/capabilities';
const check = '/api/v1/rules/drafts/check';
const save = '/api/v1/rules/drafts/save';

async function captured(page, path, action, status = 200) {
  const [response] = await Promise.all([completed(page, path), action()]);
  const json = await response.json();
  assert.equal(response.status(), status, JSON.stringify(json));
  return { request: response.request().postDataJSON(), response: json };
}
async function derive(page, revision) {
  await button(page, '派生修订').click();
  await page.getByLabel('新版本号').fill(revision);
  return captured(page, cap + '/change', () => button(page, '创建草稿').click());
}
function exactOf(asset) {
  return { id: asset.rule_id ?? asset.question_id ?? asset.subject_id ?? asset.tool_id,
    version: asset.version, hash: asset.content_hash };
}
function matchesCurrent(page, asset) {
  const url = new URL(page.url());
  for (const [name, val] of Object.entries(exactOf(asset))) assert.equal(url.searchParams.get(name), val);
}
async function geometry(page) {
  return page.evaluate(() => ({
    screen: [innerWidth, innerHeight],
    document: [document.documentElement.scrollWidth, document.documentElement.scrollHeight],
    main: [document.querySelector('main').clientWidth, document.querySelector('main').scrollWidth],
    heading: document.querySelector('h1').textContent,
    focused: document.activeElement?.textContent?.trim().slice(0, 100),
    breadcrumbs: [...document.querySelectorAll('.crumbbar li')].map((el) => el.textContent.trim()),
  }));
}
async function screenshot(page, dir, name) {
  await page.screenshot({ path: dir + '/' + name + '.png', animations: 'disabled' });
}
async function visibleLabel(page, heading) {
  await page.getByRole('heading', { name: heading, exact: true }).waitFor();
}
async function waitUrl(page, path) {
  await page.waitForURL((url) => url.pathname === path);
}
try {
  for (const [width, height] of [[1280, 800], [1440, 900], [1920, 1080]]) {
    const viewport = width + 'x' + height;
    const dir = output + '/' + viewport;
    await mkdir(dir, { recursive: true });
    const evidence = results.viewport[viewport] = { api: [], geometry: {} };
    const context = await browser.newContext({ viewport: { width, height } });
    const page = await context.newPage();
    page.setDefaultTimeout(7000);
    const prototype = await context.newPage();
    try {
      await prototype.route('https://cdn.tailwindcss.com/3.4.17', (route) =>
        route.fulfill({ body: tailwind, contentType: 'application/javascript' }));
      await prototype.goto(prototypeUrl);
      await prototype.locator('[data-nav="rules"]').click();
      await prototype.locator('#asm-hero-input').waitFor();
      await screenshot(prototype, dir, 'prototype-home');
      await prototype.locator('[data-action="asm-hero-agent"]').click();
      await wait(prototype, '结果排布预览与节点内容初版');
      await screenshot(prototype, dir, 'prototype-agent');
      await prototype.locator('[data-action="open-manual-create"]').click();
      await wait(prototype, '手动创建巡检算法');
      await screenshot(prototype, dir, 'prototype-manual');
      await prototype.locator('[data-nav="capabilities"]').click();
      await wait(prototype, /观察问题/);
      await screenshot(prototype, dir, 'prototype-capabilities');

      const failures = evidence.pageErrors = [];
      page.on('pageerror', (error) => failures.push(error.message));
      page.on('response', (response) => {
        if (new URL(response.url()).pathname.startsWith('/api/')) evidence.api.push({
          method: response.request().method(), path: new URL(response.url()).pathname, status: response.status(),
        });
      });
      await page.goto(productUrl + '/algorithms');
      await wait(page, '待装配清单');
      await page.getByLabel('搜索待装配任务').fill('stage b');
      await button(page, '吊钩下方有人作业').click();
      const requirement = await page.getByLabel('巡检需求').inputValue();
      assert.ok(requirement.includes('输出 unknown'));
      evidence.geometry.home = await geometry(page);
      await screenshot(page, dir, 'product-home');
      const beforeAgent = evidence.api.length;
      await button(page, /^Agent 沟通/).click();
      await waitUrl(page, '/algorithms/agent');
      await wait(page, '装配服务未接入');
      assert.equal(await page.getByLabel('巡检需求').inputValue(), requirement);
      assert.ok(await button(page, '发送').isDisabled());
      assert.equal(await page.getByText('未生成', { exact: true }).count(), 4);
      assert.equal(await page.locator('h1').evaluate((node) => node === document.activeElement), true);
      evidence.geometry.agent = await geometry(page);
      await screenshot(page, dir, 'product-agent');
      await page.reload();
      await wait(page, '装配服务未接入');
      assert.equal(await page.getByLabel('巡检需求').inputValue(), requirement);
      await page.goBack();
      await wait(page, '待装配清单');
      await page.goForward();
      await wait(page, '装配服务未接入');
      assert.ok(evidence.api.slice(beforeAgent).every(({ method }) => method === 'GET'));

      await button(page, '切换为手动创建').click();
      await waitUrl(page, '/algorithms/manual');
      assert.equal(await page.getByLabel('违规语义').inputValue(), requirement);
      await page.getByLabel('规则名称').fill('discard');
      await page.evaluate(() => window.history.back());
      const guard = page.getByRole('dialog', { name: '离开规则编辑？' });
      await guard.waitFor();
      await page.keyboard.press('Escape');
      assert.equal(await page.getByLabel('规则名称').inputValue(), 'discard');
      await page.evaluate(() => window.history.back());
      await guard.waitFor();
      await button(guard, '丢弃并离开').click();
      await wait(page, '装配服务未接入');
      await button(page, '切换为手动创建').click();
      await page.getByLabel('规则名称').fill('阶段 B 人员观察 ' + viewport);
      const ruleId = 'stage_b_person_' + width;
      await page.getByLabel('新算法标识').fill(ruleId);
      const subject = page.getByRole('combobox', { name: /^观察主体/ });
      const question = page.getByRole('combobox', { name: /^观察问项/ });
      const subjectValue = await subject.getByRole('option', { name: /person@1/ }).getAttribute('value');
      const questionValue = await question.getByRole('option', { name: /person_mask_observation@1/ }).getAttribute('value');
      await subject.selectOption(subjectValue);
      await question.selectOption(questionValue);
      await page.getByLabel('触发字段').selectOption('mask_absent');
      evidence.geometry.manual = await geometry(page);
      await screenshot(page, dir, 'product-manual');
      evidence.ruleCheck = await captured(page, check, () => button(page, '继续配置判定').click());
      assert.deepEqual(evidence.ruleCheck.response.errors, []);
      await wait(page, 'AST 校验通过');
      const saveCount = evidence.api.filter(({ path }) => path === save).length;
      evidence.ruleSave = await captured(page, save, () => button(page, '保存巡检项草稿').click());
      await wait(page, '以此版本创建修订');
      assert.equal(evidence.api.filter(({ path }) => path === save).length, saveCount + 1);
      assert.deepEqual(exactOf(evidence.ruleSave.response),
        { id: ruleId, version: '1', hash: evidence.ruleCheck.response.rule_ref.content_hash });
      matchesCurrent(page, evidence.ruleSave.response);
      await page.reload();
      await visibleLabel(page, '阶段 B 人员观察 ' + viewport);
      await screenshot(page, dir, 'product-rule-readback');

      await nav(page, '能力中心').click();
      const targetQ = button(page, /person_mask_observation/).and(page.locator('.asset-row'));
      await targetQ.click();
      await wait(page, '任务描述');
      const previewLabel = '模型片段与平台契约预览';
      assert.equal(await page.locator('.snippet-disclosure').getAttribute('open'), null);
      assert.ok(!evidence.api.some(({ path }) => path.endsWith('/observation-preview')));
      await screenshot(page, dir, 'product-question');
      evidence.questionDerived = await derive(page, 'stage-b-' + width);
      assert.equal(await targetQ.count(), 1);
      const definition = '从原图观察目标口鼻。'.repeat(14);
      await page.getByLabel('任务描述').fill(definition);
      evidence.preview = await captured(page, cap + '/observation-preview', () => page.getByText(previewLabel, { exact: true }).click());
      await wait(page, /超过 120 字/);
      assert.equal(evidence.preview.response.working_copy.observation_definition, definition);
      await page.getByRole('tab', { name: '观察判据编排预览' }).focus();
      await page.keyboard.press('ArrowRight');
      await wait(page, /未保存任务描述/);
      assert.equal(await page.getByRole('tab', { name: '平台资产契约' }).getAttribute('aria-selected'), 'true');
      await screenshot(page, dir, 'product-question-contract');
      evidence.questionSaved = await captured(page, cap + '/change', () => button(page, '保存草稿').click());
      await wait(page, '草稿已保存');
      matchesCurrent(page, evidence.questionSaved.response);
      await page.reload();
      assert.equal(await page.getByLabel('任务描述').inputValue(), definition);
      assert.equal(await page.locator('.snippet-disclosure').getAttribute('open'), null);

      await button(page, /^观察主体 \(/).click();
      const [historic] = await Promise.all([completed(page, cap + '/subject-grounding', 'GET'),
        button(page, /non_motor_vehicle@1/).click()]);
      evidence.historical = { response: await historic.json(), status: historic.status() };
      assert.equal(historic.status(), 200);
      await wait(page, 'electric bicycle');
      await derive(page, 'stage-b-' + width);
      const batch = page.getByLabel('批量添加定位提示词');
      await batch.fill('cargo bike, electric bicycle, cargo bike');
      await button(page, '添加词条').click();
      evidence.duplicateTerms = await captured(page, cap + '/change', () => button(page, '保存草稿').click(), 422);
      await wait(page, '此词已在上方填写。');
      await screenshot(page, dir, 'product-subject-validation');
      await button(page, '移除定位提示词 3').click();
      assert.equal(await page.locator('details.preview').getAttribute('open'), null);
      await page.getByText('N03 定位词串预览 · 工作副本', { exact: true }).click();
      await wait(page, 'cargo bike, electric bicycle');
      await screenshot(page, dir, 'product-subject-preview');
      evidence.subjectSaved = await captured(page, cap + '/change', () => button(page, '保存草稿').click());
      await wait(page, '草稿已保存');
      matchesCurrent(page, evidence.subjectSaved.response);
      assert.deepEqual(evidence.subjectSaved.response.grounding_terms, ['cargo bike', 'electric bicycle']);
      await page.reload();
      assert.equal(await page.getByRole('textbox', { name: '定位提示词 1' }).inputValue(), 'cargo bike');
      assert.equal(await page.getByRole('textbox', { name: '定位提示词 2' }).inputValue(), 'electric bicycle');

      await button(page, /^扩展工具 \(/).click();
      await visibleLabel(page, 'N05 运行配置');
      assert.equal(await page.getByText('未接入', { exact: true }).count(), 2);
      const runtime = page.getByRole('region', { name: 'N05 运行配置' });
      evidence.n05Config = await runtime.innerText();
      await screenshot(page, dir, 'product-tool');
      await derive(page, 'stage-b-' + width);
      const input = page.getByLabel('输入 Schema JSON');
      await input.fill('[]');
      evidence.invalidTool = await captured(page, cap + '/change', () => button(page, '保存草稿').click(), 422);
      await input.fill(JSON.stringify({ type: 'object', properties: { threshold: { type: 'number' } } }));
      evidence.toolSaved = await captured(page, cap + '/change', () => button(page, '保存草稿').click());
      await wait(page, '草稿已保存');
      matchesCurrent(page, evidence.toolSaved.response);
      await page.reload();
      assert.deepEqual(JSON.parse(await input.inputValue()), evidence.toolSaved.response.input_schema);
      const toolContract = page.getByText('N05 工具平台注册契约 JSON', { exact: true });
      assert.equal(await toolContract.evaluate((node) => node.parentElement.open), false);
      await toolContract.click();
      const wire = JSON.parse(await toolContract.locator('..').locator('pre').innerText());
      assert.equal(wire.content_hash, evidence.toolSaved.response.content_hash);
      await screenshot(page, dir, 'product-tool-contract');

      for (const key of Object.keys(evidence.geometry)) {
        const stats = evidence.geometry[key];
        assert.deepEqual(stats.document, [width, height], JSON.stringify(stats));
        assert.equal(stats.main[0], stats.main[1], JSON.stringify(stats));
      }
      assert.deepEqual(failures, []);
      await writeFile(output + '/results.json', JSON.stringify(results, null, 2) + '\n');
      console.log(viewport + ' passed');
    } finally {
      await context.close();
    }
  }
} finally {
  await writeFile(output + '/results.json', JSON.stringify(results, null, 2) + '\n');
  await browser.close();
}
