import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { capabilities, questionInputs } from '../api/workbench';
import type { CatalogAsset, Schema } from '../api/workbench';
import { AssetDetail } from './Detail';
import { ModelSnippetPreview } from './ModelSnippetPreview';
import { N04InputPreview } from './N04InputPreview';
import { N04ModelInput } from './N04ModelInput';
import { SubjectGrounding } from './SubjectGrounding';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const hash = 'sha256:' + 'f'.repeat(64);
const bare = '6af0ab466086e5fca210eb7111e1128bacb8e0aa5c06549cab6f68d59f03939b';
const ref = { asset_id: 'saved-q', version: '2', content_hash: hash };
const hidden = {
  ...ref, asset_type: 'private-type', lifecycle_status: 'published', subject_id: 'private-subject',
  parent_subject_id: 'private-parent', created_at: 'hidden', updated_at: 'hidden',
  metadata: { content_hash: hash, asset_id: 'private-asset' }, sha256: hash,
};
const nestedManagement = {
  audit_log: '仅后台审计条目 1037', editor_notes: '内部工单 8840', component_refs: ['归档内部键 551'],
};
const leak = /sha256|content_hash|asset_id|asset_type|\bversion\b|lifecycle_status|\bmetadata\b|subject_id|parent_subject_id|created_at|updated_at|private-type|private-asset|audit_log|editor_notes|component_refs|仅后台审计条目|内部工单|归档内部键|[a-f0-9]{64}/i;
const actions = { updated: vi.fn(), notify: vi.fn() };

function visibleText(root: Element): string {
  return Array.from(root.childNodes).map((node) => {
    if (!(node instanceof Element)) return node.textContent;
    if (node instanceof HTMLDetailsElement && !node.open) return node.querySelector('summary')?.textContent;
    return visibleText(node);
  }).join(' ');
}

test('legacy question displays actual text and nested output lines, with closed technical metadata', async () => {
  vi.spyOn(capabilities, 'observationPreview').mockResolvedValue({
    ...hidden, contract: { ...hidden, structured_prompt: hidden },
    snippet: { ...hidden, guidance: ['辨认黄色雨伞'], lines: [{ ...hidden, text: 'visible · boolean' }] },
  } as unknown as Schema['ObservationPreview']);
  const { container } = render(<ModelSnippetPreview exact={ref} />);
  fireEvent.click(screen.getByText('N04 问项与返回约束'));
  expect(await screen.findByText('辨认黄色雨伞')).toBeVisible();
  expect(screen.getByText('visible · boolean')).toBeVisible();
  expect(screen.getByText('技术元数据').closest('details')).not.toHaveAttribute('open');
  expect(visibleText(container)).not.toMatch(leak);
  expect(screen.queryByText('模型片段与平台契约预览')).not.toBeInTheDocument();
});

test('new working copy passes current fields and removes nested transport governance from view', async () => {
  const response = (target: string, answers: string[]): Schema['SingleQuestionPreview'] => ({
    source: 'unsaved_draft', request: {
      ...hidden,
      messages: [{ ...hidden, role: 'system', content: '观察事实\n' + JSON.stringify({
        Q000000: { ...hidden, target, output: [...answers, 'unknown'] },
      }) }, { ...hidden, role: 'user', content: [{ ...hidden, type: 'image_url', image_url: { url: null } },
        { type: 'text', text: JSON.stringify([{ ...hidden, i: 1, box: [1, 2, 3, 4], q: ['Q000000'] }]) }] }],
      structured_outputs: { json: { ...hidden, type: 'string', enum: answers } },
    },
  });
  const preview = vi.spyOn(questionInputs, 'single').mockImplementation(async ({ observation }) =>
    response(observation!.target, observation!.output));
  const { container, rerender } = render(<N04InputPreview draft observation={{ target: '观察蓝色车辆' + bare, output: ['蓝色', '其他'] }} />);
  fireEvent.click(screen.getByText('N04 输入预览'));
  const initial = await screen.findByText(/观察蓝色车辆/);
  expect(initial).toBeVisible();
  expect(initial.textContent).toMatch(/蓝色车辆.*蓝色.*其他/);
  expect(visibleText(container)).not.toMatch(leak);
  rerender(<N04InputPreview draft observation={{ target: '观察红雨衣', output: ['红色'] }} />);
  expect(screen.queryByText(/观察蓝色车辆/)).not.toBeInTheDocument();
  expect(await screen.findByText(/观察红雨衣/)).toBeVisible();
  fireEvent.click(screen.getByText(/请求携带的 Guided Schema/));
  expect(within(screen.getByRole('region', { name: 'Guided Schema' })).getByText(/红色/)).toBeVisible();
  expect(visibleText(container)).not.toMatch(leak);
  expect(preview).toHaveBeenLastCalledWith({ ref: undefined, observation: { target: '观察红雨衣', output: ['红色'] } }, expect.any(AbortSignal));
});

test.each([false, true])('historical v1 projects published or archived messages, with archive=%s', (archived) => {
  const payload = {
    ...hidden, response_format: { ...hidden, type: 'json_object' },
    messages: [{ ...hidden, role: 'user', content: [
      { ...hidden, type: 'image_url', attachment_digest: hash },
      { ...hidden, type: 'image_url', attachment_digest: hash },
      { ...hidden, type: 'text', text: '核对标注对象\n' + JSON.stringify({
        tasks: [{ ...hidden, question_index: 2, target_index: 3 }],
        questions: [{ ...hidden, question_index: 2, observation_definition: '观察玻璃反光',
          prompt_template: { ...hidden, sections: [{ text: '观察蓝色玻璃', ...nestedManagement }, { text: '再核对反光' }], uncertainty: '遮挡或边界不可辨时报告 unknown。' + bare },
          output_fields: [{ ...hidden, name: '玻璃反光程度', field_key: 'reflective', value_type: {
            ...hidden, kind: 'object', fields: [{ field_key: 'blue', value_type: { kind: 'boolean', ...nestedManagement }, required: true }],
          } }] }],
        prompt_assets: [{ ...hidden, prompt: { ...hidden, text: '仅报告玻璃边界', sections: [{ text: '附加定义' + bare, ...nestedManagement }] } }],
      }) },
    ] }],
  };
  const { container } = render(<N04ModelInput payload={payload} detail={archived ? {
    ...hidden, image_digest: hash, image: null,
  } as unknown as Schema['ArchivedObservationDetail'] : undefined} />);
  expect(screen.getByText('1. user')).toBeVisible();
  expect(screen.getByText('历史标注图')).toBeVisible();
  expect(visibleText(container)).toContain('观察玻璃反光');
  expect(visibleText(container)).toContain('reflective');
  expect(visibleText(container)).toContain('玻璃反光程度');
  expect(visibleText(container)).toContain('遮挡或边界不可辨时报告 unknown。');
  expect(visibleText(container)).toContain('仅报告玻璃边界');
  expect(visibleText(container)).toContain('附加定义');
  expect(visibleText(container)).toMatch(/观察蓝色玻璃[\s\S]*再核对反光[\s\S]*遮挡或边界不可辨/);
  expect(visibleText(container)).not.toMatch(leak);
  if (archived) {
    const technical = screen.getByText('技术元数据').closest('details');
    expect(technical).not.toHaveAttribute('open');
    expect(technical).toHaveTextContent('仅后台审计条目');
  }
});

test('an unbound historical draft shows the selected message structure inline', async () => {
  vi.spyOn(questionInputs, 'historicalDraft').mockImplementation(async ({ wire_version }) => ({
    wire_version: wire_version ?? '2', compiled_versions: [],
    request: {
      response_format: { type: 'json_object' },
      messages: [{ role: 'user', content: [
        { type: 'image_url', image_url: { url: null } }, { type: 'image_url', image_url: { url: null } },
        { type: 'text', text: '固定指令\n' + JSON.stringify(wire_version === '1' ? {
          prompt_assets: [], questions: [{ question_index: 0, observation_definition: '玻璃草稿',
            prompt_template: { sections: [{ text: '观察蓝色玻璃', ...nestedManagement }, { text: '再观察边缘' }], uncertainty: '边界不可见时报告未知' + bare } }],
        } : { questions: [{ question_index: 0, guidance: ['玻璃草稿', '边界不可见时报告未知' + bare] }] }) },
      ] }],
    },
  }));
  const { container } = render(<N04InputPreview exact={ref} legacy draft legacyDraft={{ draftDefinition: '玻璃草稿' }} />);
  fireEvent.click(screen.getByText('N04 输入预览'));
  expect(await screen.findByText(/玻璃草稿/)).toBeVisible();
  expect(screen.getByText('1. user')).toBeVisible();
  expect(screen.getByText('原图')).toBeVisible();
  expect(screen.getByText('历史标注图')).toBeVisible();
  expect(screen.getByText(/json_object/)).toBeVisible();
  expect(screen.getByText(/未绑定历史渲染器/)).toBeVisible();
  expect(visibleText(container)).not.toMatch(leak);
  fireEvent.change(screen.getByLabelText('历史渲染结构'), { target: { value: '1' } });
  expect(await screen.findByText(/uncertainty/)).toBeVisible();
  expect(visibleText(container)).toMatch(/观察蓝色玻璃[\s\S]*再观察边缘/);
  expect(visibleText(container)).not.toMatch(leak);
});

test('rule preview preserves nested business criteria and removes governance', () => {
  const audit = {
    audit_log: '仅平台审计独立哨兵 3127',
    editor_notes: '仅运营备注独立哨兵 6241',
    component_refs: ['仅平台引用独立哨兵 3951'],
    operatorTrace: { allow: '自定义审计轨迹 4306' },
  };
  const rule = { ...hidden, asset_type: 'rule', name: '业务规则',
    rule_id: 'rule', description: '',
    violation_semantics: {
      ...hidden, ...audit, when: '已确认越线且无临时豁免',
      exception: { ...hidden, ...audit, allow: '引导区内放行' },
      exceptions: [
        { ...audit, region: '临时引导区', result: '放行' },
        { ...audit, condition: '只限人工引导' + bare },
      ],
    },
    ast_definition: { root: { node_type: 'literal', value: '条件满足' + bare, ...hidden } },
  } as unknown as CatalogAsset;
  const { container } = render(<AssetDetail asset={rule} {...actions} />);
  fireEvent.click(screen.getByText('N06 判定表达式预览'));
  const preview = container.querySelector('details.preview[open]')!;
  expect(screen.getByLabelText('规则业务语义').textContent).toBe(JSON.stringify({
    when: '已确认越线且无临时豁免',
    exception: { allow: '引导区内放行' },
    exceptions: [
      { region: '临时引导区', result: '放行' },
      { condition: '只限人工引导〔技术引用〕' },
    ],
  }, null, 2));
  expect(visibleText(preview)).toContain('条件满足');
  expect(visibleText(preview)).not.toMatch(leak);
  expect(visibleText(preview)).not.toMatch(/operatorTrace|3127|6241|3951|4306/);
});

test('denied archive shows the permission state without displaying an error payload', async () => {
  vi.spyOn(questionInputs, 'archiveSources').mockRejectedValue(new Error('HTTP 403\n' + JSON.stringify(hidden)));
  vi.spyOn(questionInputs, 'scenes').mockResolvedValue([]);
  const { container } = render(<N04InputPreview exact={ref} legacy />);
  fireEvent.click(screen.getByText('N04 输入预览'));
  fireEvent.click(await screen.findByRole('button', { name: '实发归档' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('当前账号无权读取此来源。');
  expect(visibleText(container)).not.toMatch(leak);
});

test('missing historical localization exposes no error response or fallback to latest version', async () => {
  const read = vi.spyOn(capabilities, 'historicalGrounding').mockRejectedValue(new Error(JSON.stringify(hidden)));
  const subject = { ...hidden, asset_type: 'subject', grounding_terms: null,
    name: '行人', subject_id: 'human', subject_type: 'object' } as unknown as Schema['SubjectDefinition'];
  const { container } = render(<SubjectGrounding subject={subject} draft={false} busy={false} terms={[]} errors={{}} setTerms={vi.fn()} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('历史定位配置读取失败');
  fireEvent.click(screen.getByText('N03 模型输入预览'));
  expect(screen.getByText('当前来源没有可供预览的定位短语。')).toBeVisible();
  expect(visibleText(container)).not.toMatch(leak);
  expect(read).toHaveBeenCalledWith({ asset_id: 'human', version: ref.version, content_hash: hash }, expect.any(AbortSignal));
});

test('subject draft and tool declaration use ordered phrases and allowed schema fields', () => {
  const subject = { ...hidden, asset_type: 'subject', subject_type: 'object', name: '行人' } as unknown as Schema['SubjectDefinition'];
  const subjectPanel = render(<SubjectGrounding subject={subject} draft busy={false}
    terms={['cargo bike', '', 'electric bicycle']} errors={{}} setTerms={vi.fn()} />);
  fireEvent.click(screen.getByText('N03 模型输入预览'));
  const list = screen.getByRole('list', { name: '检测短语' });
  expect(within(list).getAllByRole('listitem').map((item) => item.textContent)).toEqual(['cargo bike', 'electric bicycle']);
  expect(visibleText(list.parentElement!)).not.toMatch(leak);
  subjectPanel.unmount();

  const tool = { ...hidden, description: '', asset_type: 'tool', name: '距离计算', tool_id: 'measure',
    implementation_ref: 'distance-worker', implementation_version: '1', supported_scopes: ['OBJECT'],
    input_schema: { ...hidden, type: 'object', properties: { minimum_gap: { ...hidden, type: 'number', minimum: 0.2 } } },
    output_schema: [],
  } as unknown as CatalogAsset;
  const { container } = render(<AssetDetail asset={tool} {...actions} />);
  fireEvent.click(screen.getByText('N05 工具入参预览'));
  const toolPreview = container.querySelector('details.preview[open]')!;
  expect(visibleText(toolPreview)).toContain('minimum_gap');
  expect(visibleText(toolPreview)).toContain('0.2');
  expect(visibleText(toolPreview)).not.toMatch(leak);
});
