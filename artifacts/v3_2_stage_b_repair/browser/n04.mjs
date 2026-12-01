import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';

const { chromium } = createRequire(process.env.JIMU_PLAYWRIGHT)('playwright');
const browser = await chromium.launch({ executablePath: process.env.JIMU_CHROMIUM, headless: true });
const base = process.env.JIMU_PRODUCT || 'http://127.0.0.1:23962';
const output = new URL('.', import.meta.url);
const previewPath = '/api/v1/capabilities/observation-preview';
const evidence = { chromium: browser.version(), viewports: {} };
try {
  for (const [width, height] of [[1280, 800], [1440, 900], [1920, 1080]]) {
    const size = width + 'x' + height;
    const out = new URL(size + '/', output);
    await mkdir(out, { recursive: true });
    const same = evidence.viewports[size] = { exact: [], issues: [] };
    const page = await browser.newPage({ viewport: { width, height } });
    const rows = await page.request.get(base + '/api/v1/capabilities').then((res) => res.json());
    page.on('pageerror', (error) => same.issues.push(error.message));
    const names = ['a', 'b'];
    const button = (name) => page.getByRole('button', { name, exact: true });
    const summary = page.getByText('模型片段与平台契约预览', { exact: true });
    const search = (asset) => new URLSearchParams({ id: asset.question_id,
      version: asset.version, hash: asset.content_hash });
    const previewResponse = () => page.waitForResponse((reply) => new URL(reply.url()).pathname === previewPath);
    for (const name of names) {
      const asset = rows.find((row) => row.question_id === 'review_question_' + name && row.version === '1');
      await page.goto(base + '/capabilities?' + search(asset));
      await summary.waitFor();
      assert.equal(await page.locator('.snippet-disclosure').getAttribute('open'), null);
      const [response] = await Promise.all([previewResponse(), summary.click()]);
      assert.equal(response.status(), 200);
      const wire = await response.json();
      same.exact.push(wire);
      const guidance = page.locator('.observation-guidance pre');
      await guidance.waitFor();
      const contents = await guidance.innerText();
      assert.ok(contents.includes(asset.structured_prompt.inspection_criteria));
      assert.ok(contents.includes(asset.structured_prompt.text));
      assert.ok(!contents.includes('PLATFORM-ONLY'));
      assert.ok(!contents.includes('review_question_'));
      assert.deepEqual(wire.snippet.diagnostics, []);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
      await page.screenshot({ path: new URL('review-question-' + name + '.png', out).pathname });
    }
    await button('派生修订').click();
    await page.getByLabel('新版本号').fill('b-repair-' + width);
    await button('创建草稿').click();
    const edit = page.getByText('编辑草稿结构化提示词', { exact: true });
    await edit.waitFor();
    await edit.click();
    const textbox = page.getByLabel('结构化提示词声明');
    const prompt = JSON.parse(await textbox.inputValue());
    prompt['review/unsupported'] = 'PRIVATE-UNKNOWN-VALUE';
    prompt.instructions = ['Additional supported observation', false];
    await textbox.fill(JSON.stringify(prompt, null, 2));
    const [draft] = await Promise.all([previewResponse(), summary.click()]);
    assert.equal(draft.status(), 200);
    same.draft = await draft.json();
    assert.deepEqual(same.draft.snippet.diagnostics, [
      { path: '/instructions/1', code: 'invalid_shape' },
      { path: '/review~1unsupported', code: 'unmapped_member' },
    ]);
    const status = page.getByText('以下位置需要修正后才能生成正式 N04 V2 请求。');
    await status.waitFor();
    assert.ok(await page.getByText('/review~1unsupported', { exact: true }).isVisible());
    assert.ok(await page.getByText('/instructions/1', { exact: true }).isVisible());
    assert.ok((await page.locator('.observation-guidance pre').innerText()).includes('Additional supported observation'));
    assert.ok(!(await status.locator('..').innerText()).includes('PRIVATE-UNKNOWN-VALUE'));
    await status.scrollIntoViewIfNeeded();
    await page.screenshot({ path: new URL('draft-diagnostics.png', out).pathname });
    assert.deepEqual(same.issues, []);
    console.log(size + ' passed');
    await page.close();
  }
} finally {
  await writeFile(new URL('n04-browser.json', output), JSON.stringify(evidence, null, 2) + '\n');
  await browser.close();
}
