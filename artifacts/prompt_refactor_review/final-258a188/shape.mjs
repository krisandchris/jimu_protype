import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.JIMU_PLAYWRIGHT || 'playwright');
const url = process.env.JIMU_REVIEW_URL || 'http://127.0.0.1:15186';
const out = fileURLToPath(new URL('.', import.meta.url));
const id = 'parking_boundary_review';
const key = 'runtime_hint_shape';
const object = { '0': '同一叶子' };
const array = ['同一叶子'];
const cases = [
  { name: 'object_to_array', from: '5', to: '6', removed: '{', added: '[', leaves: ['同一叶子'] },
  { name: 'array_to_object', from: '6', to: '5', removed: '[', added: '{', leaves: ['同一叶子'] },
  { name: 'empty_containers', from: '7', to: '8', removed: '{}', added: '[]', leaves: [] },
  { name: 'container_and_leaf', from: '5', to: '9', removed: '同一叶子', added: '新叶子', leaves: ['同一叶子', '新叶子'] },
  { name: 'equal', from: '5', to: '10', leaves: [] },
];
const variants = [
  ['5', object], ['6', array], ['7', {}], ['8', []], ['9', ['新叶子']], ['10', object],
];
const ref = ({ question_id, version, content_hash }) => ({ asset_id: question_id, version, content_hash });
const browser = await chromium.launch();
const evidence = { browser: browser.version(), cases: {} };

async function post(request, route, body) {
  const response = await request.post('/api/v1/' + route, { data: body });
  assert.equal(response.status(), 200, await response.text());
  return response.json();
}

async function seed(request) {
  const response = await request.get('/api/v1/capabilities');
  assert.ok(response.ok());
  const catalog = await response.json();
  const base = catalog.find((item) => item.question_id === id && item.version === '1');
  const result = {};
  for (const [version, value] of variants) {
    const template = { ...base.structured_prompt, [key]: value };
    let saved = catalog.find((item) => item.question_id === id && item.version === version);
    if (!saved) {
      const draft = await post(request, 'capabilities/change', { expected: base, action: 'derive', version });
      saved = await post(request, 'capabilities/change', {
        expected: draft, action: 'save', fields: { structured_prompt: template },
      });
    }
    const reply = await post(request, 'capabilities/observation-preview', { ref: ref(saved) });
    assert.deepEqual(reply.contract.ref, ref(saved));
    assert.deepEqual(reply.contract.structured_prompt, template);
    result[version] = reply;
  }
  return result;
}

try {
  const baseline = JSON.parse(await readFile(join(out, 'dom-api.json'), 'utf8'));
  for (const [width, height] of [[1440, 900], [1280, 800]]) {
    const viewport = width + 'x' + height;
    const context = await browser.newContext({ baseURL: url, viewport: { width, height } });
    const page = await context.newPage();
    const failures = [];
    page.on('pageerror', (error) => failures.push(String(error)));
    const versions = await seed(page.request);
    assert.deepEqual(versions['5'].snippet, versions['6'].snippet);
    assert.notEqual(versions['5'].contract.ref.content_hash, versions['6'].contract.ref.content_hash);
    await page.goto('/', { waitUntil: 'networkidle' });
    await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '版本与影响', exact: true }).click();
    await page.getByLabel('业务标识').selectOption(id);
    const baselineSelect = page.locator('select').and(page.getByLabel('基准版本'));
    const candidateSelect = page.locator('select').and(page.getByLabel('目标版本'));
    evidence.cases[viewport] = {};

    for (const { name, from, to, removed, added, leaves } of cases) {
      console.log(viewport + ' ' + name);
      const before = versions[from].contract;
      const after = versions[to].contract;
      const body = { asset_type: 'question', before: before.ref, after: after.ref };
      const reply = await post(page.request, 'inspection/impact', body);
      assert.deepEqual(reply.diff.before, body.before);
      assert.deepEqual(reply.diff.after, body.after);
      assert.deepEqual(reply.observation_diff.lines, []);
      assert.equal(reply.observation_diff.before_character_count, versions[from].snippet.character_count);
      assert.equal(reply.observation_diff.after_character_count, versions[to].snippet.character_count);
      await baselineSelect.selectOption({ label: 'v' + from });
      await candidateSelect.selectOption({ label: 'v' + to });
      const metric = page.locator('.inspection-prompt-metric');
      await metric.waitFor();
      assert.ok((await metric.innerText()).includes('变化 0 字'));
      await page.getByText('观察判据编排预览文字无变化。').waitFor();
      const split = page.locator('.inspection-split');
      const summary = split.getByText('已保存结构化提示词有改动 · 查看行级差异');
      const lines = reply.diff.prompt_diff;
      if (removed === undefined) {
        assert.deepEqual(lines, []);
        assert.equal(await summary.count(), 0);
      } else {
        assert.ok(lines.some((line) => line.startsWith('- ') && line.includes(removed)));
        assert.ok(lines.some((line) => line.startsWith('+ ') && line.includes(added)));
        assert.ok(lines.some((line) => line.includes(key)));
        for (const leaf of leaves) assert.ok(lines.some((line) => line.includes(leaf)));
        if (name === 'container_and_leaf') {
          assert.ok(lines.some((line) => line.startsWith('- ') && line.endsWith('{')));
          assert.ok(lines.some((line) => line.startsWith('+ ') && line.endsWith('[')));
        }
        await summary.click();
        const panel = split.getByLabel('结构化提示词行级差异', { exact: true });
        await panel.waitFor();
        const domLines = (await panel.locator('code').allTextContents()).map((line) => line.slice(0, -1));
        assert.deepEqual(domLines, lines);
      }
      evidence.cases[viewport][name] = { before, after, reply, visible: await split.innerText() };

      if (name === 'object_to_array') {
        assert.deepEqual(before.structured_prompt[key], object);
        assert.deepEqual(after.structured_prompt[key], array);
        await split.scrollIntoViewIfNeeded();
        const geometry = await split.evaluate((element) => {
          const box = element.getBoundingClientRect();
          return { x: box.left, y: box.top, right: box.right, bottom: box.bottom, width: innerWidth,
            height: innerHeight, documentWidth: document.documentElement.scrollWidth };
        });
        assert.ok(geometry.y >= -1 && geometry.bottom <= height + 1 && geometry.documentWidth <= width);
        evidence.cases[viewport][name].geometry = geometry;
        await page.screenshot({ path: join(out, viewport, '03-impact.png'), animations: 'disabled' });
        const html = await split.evaluate((element) => element.outerHTML);
        await writeFile(join(out, viewport, '03-impact.html.gz'), gzipSync(html));
      }
    }
    const equal = baseline.viewports[viewport].api.impact;
    assert.equal(equal.before_character_count, equal.after_character_count);
    assert.ok(equal.lines.some((line) => line.startsWith('-审核哨兵')));
    assert.ok(equal.lines.some((line) => line.startsWith('+审核哨兵')));
    assert.deepEqual(failures, []);
    await context.close();
    console.log(viewport + ' passed all five stored prompt shapes and equal-length guidance control');
  }
  await writeFile(join(out, 'shape-dom-api.json'), JSON.stringify(evidence, null, 2) + '\n');
} finally {
  await browser.close();
}
