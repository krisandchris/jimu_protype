import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { Shell } from '../Shell';
import { assetRef, capabilities, inspection, workbench } from '../api/workbench';
import type { CatalogAsset, Schema } from '../api/workbench';
import snapshot from '../examples/mask.json';

const records = snapshot.assets.filter((a) =>
  ['subject', 'question', 'rule'].includes(a.asset_type),
) as CatalogAsset[];
const question = records.find((a) => a.asset_type === 'question')!;
if (question.asset_type !== 'question') throw new Error('Test question unavailable');
const graphRule = records.find((a) => a.asset_type === 'rule')!;
beforeEach(() => {
  window.history.replaceState(null, '', '/');
  vi.spyOn(capabilities, 'list').mockResolvedValue(records);
  vi.spyOn(capabilities, 'historicalGrounding').mockResolvedValue(null);
  vi.spyOn(capabilities, 'observationPreview').mockResolvedValue({
    snippet: { guidance: [], lines: [], text: '- face_assessable [true / false]: 观察脸部', character_count: 40, count_unit: 'unicode_code_points' },
    contract: { ...question, ref: assetRef(question) },
  });
  vi.spyOn(inspection, 'overview').mockResolvedValue({ rows: [], algorithm_count: 0, coverage: null, online_algorithms: null, launch_passed_algorithms: 0, unresolved_points: 0 });
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute('open', '');
  };
  HTMLDialogElement.prototype.close = function () {
    this.removeAttribute('open');
  };
});

function showCapabilities() {
  render(<Shell />);
  fireEvent.click(within(screen.getByRole('navigation', { name: '主导航' })).getByRole('button', { name: '能力中心' }));
}
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

test('creates and edits a compact observation through the versioned capability API', async () => {
  const observation = { target: '观察口鼻覆盖', output: ['unknown', '覆盖'] };
  const created: Schema['QuestionDefinition-Output'] = {
    ...question,
    question_id: 'coordinate-mask',
    version: '2',
    lifecycle_status: 'draft',
    name: '新版口罩问题',
    description: '',
    observation_definition: observation.target,
    structured_prompt: { n04_single_answer_v1: observation },
    output_fields: [],
  };
  const edited = { ...observation, target: '观察口罩是否覆盖口鼻' };
  const add = vi.spyOn(capabilities, 'createQuestion').mockResolvedValue(created);
  const save = vi.spyOn(capabilities, 'change').mockResolvedValue({
    ...created,
    content_hash: 'sha256:' + '5'.repeat(64),
    observation_definition: edited.target,
    structured_prompt: { n04_single_answer_v1: edited },
  });
  const user = userEvent.setup();
  showCapabilities();
  await user.click(await screen.findByRole('button', { name: '新建观察问题' }));
  const dialog = within(screen.getByRole('dialog', { name: '新建观察问题' }));
  function fill(label: string, value: string) {
    fireEvent.change(dialog.getByRole('textbox', { name: label }), { target: { value } });
  }
  fill('问题 ID', created.question_id);
  fill('版本', created.version);
  fill('平台名称', created.name);
  fill('视觉目标', observation.target);
  fill('新增合法值', 'Unknown');
  await user.click(dialog.getByRole('button', { name: '添加合法值' }));
  expect(dialog.getByRole('alert')).toHaveTextContent('使用小写 unknown');
  fill('新增合法值', observation.output[0]);
  await user.click(dialog.getByRole('button', { name: '添加合法值' }));
  fill('新增合法值', observation.output[1]);
  await user.click(dialog.getByRole('button', { name: '添加合法值' }));
  await user.click(dialog.getByRole('button', { name: '创建草稿' }));
  await screen.findByRole('heading', { name: created.name });
  expect(add).toHaveBeenCalledWith({
    question_id: created.question_id, version: created.version,
    name: created.name, description: '', observation,
  });
  fireEvent.change(screen.getByRole('textbox', { name: '视觉目标' }), { target: { value: edited.target } });
  await user.click(screen.getByRole('button', { name: '保存草稿' }));
  await screen.findByText('草稿已保存');
  expect(save).toHaveBeenCalledWith(expect.objectContaining({
    action: 'save', expected: created, observation: edited,
  }));
  expect(new URLSearchParams(window.location.search).get('hash')).toBe('sha256:' + '5'.repeat(64));
});

test('capability filters, collapsible navigation and original workbench pages', async () => {
  showCapabilities();
  await screen.findByRole('heading', { name: question.name });
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'absent!!' } });
  expect(screen.getByText('没有符合条件的资产')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '清除筛选' }));
  fireEvent.change(screen.getByLabelText('生命周期筛选'), { target: { value: 'draft' } });
  expect(screen.getByText('没有符合条件的资产')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '扩展工具 (0)' }));
  expect(screen.getByText('当前暂无扩展工具（0）')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '折叠侧栏' }));
  expect(screen.getByRole('button', { name: '展开侧栏' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '算法工作台' }));
  fireEvent.click(screen.getByRole('button', { name: '规则试算' }));
  expect(screen.getByRole('heading', { name: '规则试算' })).toBeVisible();
});

test('the question list keeps its keyboard creation action when empty', async () => {
  vi.mocked(capabilities.list).mockResolvedValue([]);
  const user = userEvent.setup();
  showCapabilities();
  const catalog = await screen.findByRole('region', { name: '资产目录' });
  expect(within(catalog).getByText('暂无观察问题')).toBeVisible();
  const create = within(catalog).getByRole('button', { name: '新建观察问题' });
  expect(create.closest('.question-filter-row')).toContainElement(screen.getByLabelText('生命周期筛选'));
  expect(document.querySelector('.center-head')).not.toContainElement(create);
  create.focus();
  await user.keyboard('{Enter}');
  expect(screen.getByRole('dialog', { name: '新建观察问题' })).toBeVisible();
});

test('graph resolves full locks, opens each tier and returns through the same breadcrumb', async () => {
  showCapabilities();
  await screen.findByRole('heading', { name: question.name });
  fireEvent.click(screen.getByRole('button', { name: '算法视图' }));
  for (const role of ['违规判定', '观察问题', '观察主体']) {
    fireEvent.click(screen.getByRole('button', { name: new RegExp('^' + role + ' ') }));
    expect(screen.getByRole('button', { name: /核对版本引用/ })).toBeVisible();
    if (role !== '违规判定') {
      expect(screen.getByRole('button', { name: '积木视图' })).toHaveAttribute('aria-pressed', 'true');
    }
    fireEvent.click(
      within(screen.getByRole('navigation', { name: '面包屑' })).getByRole('button', {
        name: '算法视图',
      }),
    );
    expect(screen.getByRole('heading', { name: '算法组成图' })).toBeVisible();
  }
});
test('graph reports a missing exact revision instead of opening a different version', async () => {
  vi.mocked(capabilities.list).mockResolvedValue([graphRule, { ...question, version: 'other' }]);
  showCapabilities();
  await screen.findByRole('heading', { name: question.name });
  fireEvent.click(screen.getByRole('button', { name: '算法视图' }));
  expect(screen.getByText(/缺少精确版本 person_mask_observation@1/)).toBeVisible();
});

test('verify and copy the complete reference', async () => {
  const user = userEvent.setup();
  showCapabilities();
  await user.click(await screen.findByRole('button', { name: /核对版本引用/ }));
  const dialog = screen.getByRole('dialog', { name: '精确版本引用' });
  expect(within(dialog).getByText(question.content_hash)).toBeVisible();
  await user.click(within(dialog).getByRole('button', { name: '复制引用' }));
  expect(JSON.parse(await navigator.clipboard.readText())).toEqual({
    asset_id: question.question_id,
    version: question.version,
    content_hash: question.content_hash,
  });
});

test('question summary uses the version catalog and shares the collapsed preview response', async () => {
  const revision = { ...question, version: '2', lifecycle_status: 'draft' as const };
  vi.mocked(capabilities.list).mockResolvedValue([...records, revision]);
  const preview = vi.mocked(capabilities.observationPreview);
  const baseline = await preview({ ref: assetRef(question) }, new AbortController().signal);
  preview.mockClear().mockResolvedValue({
    ...baseline,
    snippet: { ...baseline.snippet, character_count: 121 },
  });
  const user = userEvent.setup();
  showCapabilities();
  const summary = await screen.findByText('121 字 · 超过 120 字');
  const disclosure = summary.closest('details')!;
  expect(disclosure).not.toHaveAttribute('open');
  expect(screen.getByText('2 个版本')).toBeVisible();
  expect(screen.getByRole('option', { name: /2 · 草稿/ })).toHaveValue(
    JSON.stringify(['question', revision.question_id, revision.version, revision.content_hash]),
  );
  const trigger = within(disclosure).getByText('N04 问项与返回约束');
  await user.click(trigger);
  await user.click(trigger);
  await user.click(trigger);
  expect(disclosure).toHaveAttribute('open');
  expect(preview).toHaveBeenCalledTimes(1);
});

test('published deletion requires secondary disclosure and confirms the exact version', async () => {
  const remove = vi.spyOn(capabilities, 'remove').mockRejectedValue(new Error('immutable_revision'));
  const user = userEvent.setup();
  showCapabilities();
  const secondary = await screen.findByText('更多版本操作');
  expect(screen.getByText('删除版本', { selector: 'button' })).not.toBeVisible();
  await user.click(secondary);
  await user.click(screen.getByRole('button', { name: '删除版本' }));
  expect(remove).not.toHaveBeenCalled();
  await user.click(within(screen.getByRole('dialog', { name: '删除版本' })).getByRole('button', { name: '确认删除' }));
  expect(remove).toHaveBeenCalledWith({ kind: 'question', ref: assetRef(question) });
  expect(await screen.findByRole('alert')).toHaveTextContent('资产库保留历史版本');
});

test('engineering snapshot validates blank inputs locally and preserves diagnostic details', async () => {
  const hash = vi.spyOn(workbench, 'hash').mockRejectedValueOnce(new Error('HTTP 422\ninvalid_declaration'))
    .mockResolvedValueOnce(assetRef(question));
  const gate = vi.spyOn(workbench, 'gate');
  showCapabilities();
  await screen.findByRole('heading', { name: question.name });
  fireEvent.click(screen.getByRole('button', { name: '工程快照校验' }));
  expect(screen.getByRole('heading', { name: '工程快照校验' })).toBeVisible();
  const assetInput = screen.getByRole('textbox', { name: '资产声明 JSON' });
  const sourceInput = screen.getByRole('textbox', { name: '声明快照 JSON' });
  const calculate = screen.getByRole('button', { name: '计算规范摘要' });
  fireEvent.change(sourceInput, { target: { value: '' } });
  fireEvent.click(screen.getByRole('button', { name: '校验快照' }));
  expect(await screen.findByText('请输入声明快照 JSON。')).toBeVisible();
  expect(gate).not.toHaveBeenCalled();
  fireEvent.change(assetInput, { target: { value: ' \n ' } });
  fireEvent.click(calculate);
  expect(await screen.findByText('请输入资产声明 JSON。')).toBeVisible();
  expect(hash).not.toHaveBeenCalled();
  fireEvent.change(assetInput, { target: { value: '{' } });
  fireEvent.click(calculate);
  expect(await screen.findByText('资产声明校验失败，请检查 JSON 格式与声明字段。')).toBeVisible();
  expect(screen.getByText(/invalid_declaration/)).toBeInTheDocument();
  fireEvent.change(assetInput, { target: { value: JSON.stringify(question) } });
  fireEvent.click(calculate);
  expect(await screen.findByText(new RegExp(question.content_hash))).toBeVisible();
});

test('engineering snapshot surfaces structural issues from a successful request and accepts a structurally valid snapshot with offline blockers', async () => {
  const gate = vi.spyOn(workbench, 'gate')
    .mockResolvedValueOnce({
      structural: {
        read_version: 1,
        snapshot: null,
        issues: [{ path: '$', code: 'invalid_declaration', detail: 'Expecting property name' }],
      },
      ready: false,
      offline: [],
      offline_status: 'not_evaluated',
    })
    .mockResolvedValueOnce({
      structural: { read_version: 1, snapshot: snapshot as Schema['DeclarativeSnapshot'], issues: [] },
      ready: false,
      offline: [],
      offline_status: 'blocked',
    });
  const { scenario_id, version, content_hash } = snapshot.release;
  const hash = vi.spyOn(workbench, 'hash').mockResolvedValue({ asset_id: scenario_id, version, content_hash });
  const user = userEvent.setup();
  window.history.replaceState(null, '', '/capabilities/digest');
  render(<Shell />);
  const input = screen.getByRole('textbox', { name: '声明快照 JSON' });
  const check = screen.getByRole('button', { name: '校验快照' });
  fireEvent.change(input, { target: { value: '{' } });
  await user.click(check);
  const error = await screen.findByRole('alert');
  expect(gate).toHaveBeenCalledWith('{');
  expect(error).toHaveTextContent('快照结构校验失败');
  expect(input).toHaveAttribute('aria-invalid', 'true');
  expect(input).toHaveAttribute('aria-describedby', error.id);
  expect(screen.queryByText('从当前快照载入')).toBeNull();
  const details = screen.getByText('查看快照结构问题');
  await user.click(details);
  expect(within(details.parentElement!).getByText('$')).toBeVisible();
  expect(within(details.parentElement!).getByText('invalid_declaration')).toBeVisible();
  expect(within(details.parentElement!).getByText('详情 Expecting property name')).toBeVisible();

  await user.click(screen.getByRole('button', { name: '载入口罩示例' }));
  expect(input).not.toHaveAttribute('aria-invalid');
  expect(details).not.toBeInTheDocument();
  await user.click(check);
  const assets = await screen.findByRole('combobox', { name: '从当前快照载入' });
  expect(screen.queryByRole('alert')).toBeNull();
  await user.selectOptions(assets, '0');
  await user.click(screen.getByRole('button', { name: '计算规范摘要' }));
  expect(hash).toHaveBeenCalledWith(JSON.stringify(snapshot.release, null, 2));
  expect(await screen.findByText(`${scenario_id}@${version} · ${content_hash}`)).toBeVisible();
});

test('derive, edit prompt and output fields, save, advance, surface backend delete protection', async () => {
  let current = { ...question, lifecycle_status: 'draft' as const, version: '2' };
  const mutate = vi.spyOn(capabilities, 'change').mockImplementation(async (cmd) => {
    if (cmd.action === 'advance') return { ...current, lifecycle_status: 'candidate' };
    if (cmd.action === 'save')
      current = { ...current, ...cmd.fields, content_hash: 'sha256:' + '1'.repeat(64) };
    return current;
  });
  vi.spyOn(capabilities, 'remove').mockRejectedValue(new Error('asset_in_use'));
  showCapabilities();
  fireEvent.click(await screen.findByRole('button', { name: '派生修订' }));
  fireEvent.change(screen.getByLabelText('新版本号'), { target: { value: '2' } });
  fireEvent.click(screen.getByRole('button', { name: '创建草稿' }));
  const edit = await screen.findByRole('textbox', { name: '判据 1' });
  const instruction = '检查"口罩"\\路径\n只看可见区域';
  fireEvent.change(edit, { target: { value: instruction } });
  fireEvent.click(screen.getByText('新增输出字段'));
  fireEvent.change(screen.getByLabelText('字段标识 3'), { target: { value: 'extra' } });
  fireEvent.change(screen.getByLabelText('字段名称或说明 3'), { target: { value: '补充' } });
  expect(screen.getByText('提交为候选')).toBeDisabled();
  fireEvent.click(screen.getByText('保存草稿'));
  await screen.findByText('草稿已保存');
  expect(mutate.mock.calls[1][0].fields?.structured_prompt).toEqual(question.structured_prompt);
  expect(mutate.mock.calls[1][0].fields?.output_fields).toEqual(expect.arrayContaining([
    expect.objectContaining({ description: instruction }),
  ]));
  expect(mutate.mock.calls[1][0].fields?.output_fields).toHaveLength(3);
  fireEvent.click(screen.getByText('提交为候选'));
  await screen.findByText('发起评审');
  expect(screen.queryByRole('textbox', { name: '判据 1' })).toBeNull();
  fireEvent.click(screen.getByText('删除版本', { selector: 'button' }));
  fireEvent.click(screen.getByText('确认删除'));
  expect(await screen.findByRole('alert')).toHaveTextContent('此版本仍被其他资产或场景引用');
});

test('tool catalog shows installed declarations and tool output contracts', async () => {
  const tool: CatalogAsset = {
    asset_type: 'tool',
    version: 'v3',
    content_hash: 'sha256:' + 'a'.repeat(64),
    tool_id: 'size_tool',
    name: '尺寸测量',
    description: '目标像素测量',
    lifecycle_status: 'published',
    supported_scopes: ['OBJECT'],
    input_schema: {},
    implementation_ref: 'size',
    implementation_version: '1',
    output_schema: [{ fact_key: 'width', nullable: false, data_type: { kind: 'integer' }, description: '像素宽度' }],
  };
  vi.mocked(capabilities.list).mockResolvedValue([...records, tool]);
  showCapabilities();
  fireEvent.click(await screen.findByRole('button', { name: '扩展工具 (1)' }));
  expect(screen.getByText('像素宽度')).toBeVisible();
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'size_tool' } });
  expect(screen.getByRole('heading', { name: '尺寸测量' })).toBeVisible();
});
