import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { operations } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { SceneNodePreviews } from './SceneNodePreviews';
import { N02RoutingEvidence } from './N02RoutingEvidence';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const hidden = {
  content_hash: 'sha256:' + 'e'.repeat(64), sha256: 'lock',
  asset_id: 'private-asset', asset_type: 'private-type', version: 'private-version',
  lifecycle_status: 'archived', metadata: { updated_at: 'injected' }, subject_id: 'private-subject',
  parent_subject_id: 'private-parent', created_at: 'injected', updated_at: 'injected',
};
const bare = '6af0ab466086e5fca210eb7111e1128bacb8e0aa5c06549cab6f68d59f03939b';
const blacklist = /sha256|content_hash|asset_id|asset_type|\bversion\b|lifecycle_status|\bmetadata\b|subject_id|parent_subject_id|created_at|updated_at|private-asset|private-type|private-parent|private-subject|[a-f0-9]{64}/i;
const audit = {
  audit_log: '仅平台审计独立哨兵 3127',
  editor_notes: '仅运营备注独立哨兵 6241',
  component_refs: ['仅平台引用独立哨兵 3951'],
  operatorTrace: { when: '自定义审计轨迹 4306' },
};
const candidateProjection = {
  when: '可见疑似越线',
  exception: { allow: '引导区内放行' },
  conditions: [{ exception: '临时引导区内放行〔技术引用〕' }],
  exceptions: [
    { region: '临时引导区', result: '放行' },
    { region: '施工围栏内', result: '等待确认' },
  ],
};

function visibleText(root: Element): string {
  return Array.from(root.childNodes).map((node) => {
    if (!(node instanceof Element)) return node.textContent;
    if (node instanceof HTMLDetailsElement && !node.open) return node.querySelector('summary')?.textContent;
    return visibleText(node);
  }).join(' ');
}

const ref = { asset_id: 'walking-person', version: '1', content_hash: hidden.content_hash };
const ruleRef = { ...ref, asset_id: 'approved-person-rule' };
const questionRef = { ...ref, asset_id: 'walking-visibility' };
const toolRef = { ...ref, asset_id: 'compute-length' };
const ast = {
  ...hidden, node_type: 'binary', operator: 'eq',
  left: { ...hidden, node_type: 'fact_ref', declaration: {
    fact_ref: { ...hidden, source: 'observation', question_ref: questionRef, field_key: 'visibility' },
  } },
  right: { ...hidden, node_type: 'literal', value: '面部可见' + bare },
};
const bundle = {
  ...hidden, active_category_ids: ['遮挡检测'],
  category_catalog: { entries: [{ ...hidden, category_id: '遮挡检测' }] },
  n04_plan: { question_catalog: { entries: [{ question_ref: questionRef, question_index: 0 }] } },
  n05_plan: { steps: [{ ...hidden, tool_ref: toolRef, tool_scope: 'OBJECT', input_binding: {
    ...hidden, geometry: { ...hidden, padding: 12, remark: '保留边缘' + bare, [bare]: 'private-asset' },
  }, dependency_template_step_ids: [], precondition_expression: null }] },
  rules: [{ ...hidden, category_id: '遮挡检测', question_bindings: [], compiled_ast: { ...hidden, rule_ref: ruleRef, ast: { root: ast } } }],
  ranking_policy: { ...hidden, top_k: 3, min_candidate_score: 0.65 },
  mapping_policy: { ...hidden, margin: 0.1, empty_ranking_non_violation_threshold: 0.81 },
  engineering_manifest: {
    ...hidden,
    image_quality_policy: { ...hidden, degraded_action: 'reject', minimum_resolution: [320, 240],
      minimum_usable_area_ratio: 0.35, allowed_blur_range: [0.1, 0.4], allowed_occlusion_ratio: 0.7 },
    selection: [{ ...hidden, rule_ref: ruleRef, category_id: '遮挡检测', applicable_subject_refs: [ref],
      violation_semantics: { ...hidden, when: '已确认越线且无临时豁免' + bare }, candidate_definition: {
        ...hidden, ...audit, when: '可见疑似越线',
        exception: { ...audit, allow: '引导区内放行' },
        conditions: [{ ...hidden, ...audit, exception: '临时引导区内放行' + bare }],
        exceptions: [
          { ...audit, region: '临时引导区', result: '放行' },
          { ...audit, region: '施工围栏内', result: '等待确认' },
        ],
      } }],
    prompts: [{ ...hidden, prompt: { ...hidden, purpose: 'n02_selection', default_mode: 'subject', subject_threshold: 0.42,
      rules: [{ ...hidden, label: 'pedestrian ' + bare }] } }],
    tool_capabilities: [{ ...hidden, tool_ref: toolRef }],
    graph: {
      execution_config: { ...hidden, timeout_ms: 6000 }, bindings: [
        { stage: 'n02', io_version: 'stage1-n02-selection/4' },
        { ...hidden, stage: 'n06', io_version: 'n06-coordinate-jev/1' },
        { ...hidden, stage: 'n05', slot_id: toolRef.asset_id },
      ],
      grounding_profiles: [{ ...hidden, subject_ref: ref,
        profile: { ...hidden, target_description: '步行的行人' + bare, terms: ['', 'walking person', null, 'pedestrian near gate ' + bare] } }],
    },
  },
};
const coordinate = {
  ...hidden, question_groups: [],
  system_prompt: '仅报告画面事实',
  coordinate_catalog: { Q000000: { ...hidden, target: '能否看清人脸' + bare, output: ['可见', '不可见'] }, metadata: hidden },
};
const expectedPreviews = [
  ['n01', 'N01 质量门禁规则预览', ['320 × 240', '0.35', '质量降级时拦截。']],
  ['n02', 'N02 触发与路由规则预览', [
    '可见疑似越线', '临时引导区内放行', '主体路由', 'pedestrian', '0.42', '以选中帧的 N02 回执为准',
  ]],
  ['n03', 'N03 模型输入预览', ['工程目标描述 · 步行的行人', 'walking person', 'pedestrian near gate']],
  ['n04', 'N04 VLM 问项与输出预览', ['仅报告画面事实', 'Q000000', '能否看清人脸', '返回枚举 · 可见、不可见']],
  ['n05', 'N05 工具入参预览', ['"padding": 12', '请求超时 6000 ms', '保留边缘']],
  ['n06', 'N06 判定与映射规则预览', [
    '可见疑似越线', '临时引导区内放行', '独立 AST', '问项 1.visibility eq', '面部可见',
    '激活类别达到 0.65 后，按分数降序、同分按类别排序，取前 3 项。', '无候选，非违规分数达到 0.81',
  ]],
] as const;

test.each(expectedPreviews)(
  '%s opens the node business view while nested lock data stays hidden',
  (node, title, values) => {
    const compiled = { bundle, observation: coordinate } as unknown as Schema['SceneCompiledPreview'];
    const { container } = render(<SceneNodePreviews compiled={compiled} metadata={() =>
      <details><summary>技术元数据</summary><pre>{JSON.stringify(hidden)}</pre></details>} />);
    const panel = container.querySelector<HTMLElement>(`details[data-node="${node}"]`)!;
    const preview = within(panel);
    const summary = preview.getByText(title, { selector: 'details[data-node] > summary' });
    expect(summary).toBeVisible();
    expect(panel).not.toHaveAttribute('open');
    fireEvent.click(summary);
    expect(panel).toHaveAttribute('open');
    expect(panel.querySelector('details[open]')).toBeNull();
    const body = panel.querySelector<HTMLElement>('.scene-node-body')!;
    expect(body).toBeVisible();
    const text = visibleText(panel);
    expect(text).not.toMatch(blacklist);
    const businessText = visibleText(body).replace(/\s+/g, ' ');
    values.forEach((value) => expect(businessText).toContain(value));
    if (node === 'n02' || node === 'n06') {
      const label = node === 'n02' ? '规则概率 · Candidate condition' : '模型判据 · 业务字段投影';
      const condition = within(body).getByRole('region', { name: label });
      expect(condition.textContent).toBe(JSON.stringify(candidateProjection, null, 2));
      expect(text).not.toMatch(/audit_log|editor_notes|component_refs|operatorTrace|3127|6241|3951|4306/);
      expect(text).not.toContain('已确认越线且无临时豁免');
    }
    expect(screen.queryByText('N04 联合观察')).not.toBeInTheDocument();
  },
);

test('legacy compiled question uses the historical fields while an uncompiled draft states what is pending', () => {
  const legacy = { bundle, observation: {
    ...hidden, coordinate_catalog: null,
    question_groups: [{ ...hidden, question_index: 0, guidance: ['观察蓝色行李箱'], first_line: 0, line_count: 1 }],
    lines: [{ ...hidden, field_key: 'visible', text: 'visible · boolean' }],
  } } as unknown as Schema['SceneCompiledPreview'];
  const { container, rerender } = render(<SceneNodePreviews compiled={legacy} />);
  fireEvent.click(screen.getByText('N04 VLM 问项与输出预览'));
  const panel = container.querySelector('[data-node=n04]')!;
  expect(visibleText(panel)).toContain('观察蓝色行李箱');
  expect(visibleText(panel)).toContain('visible · boolean');
  expect(visibleText(panel)).not.toMatch(blacklist);
  rerender(<SceneNodePreviews />);
  expect(visibleText(panel)).toContain('可执行问项目录和输出约束待编译');
  expect(visibleText(panel)).not.toMatch(blacklist);
});

test('object scorer shows its threshold and leaves the JEV mapping absent', () => {
  const objectBundle = {
    ...bundle, engineering_manifest: { ...bundle.engineering_manifest, graph: {
      ...bundle.engineering_manifest.graph,
      bindings: [{ ...hidden, stage: 'n06', io_version: 'n06-coordinate-object-match/1' }],
    } },
  };
  render(<SceneNodePreviews compiled={{ bundle: objectBundle, observation: coordinate } as unknown as Schema['SceneCompiledPreview']} />);
  fireEvent.click(screen.getByText('N06 判定与映射规则预览'));
  expect(screen.getByText(/对象–规则评分。分数达到 0.65/)).toBeVisible();
  expect(screen.getByText('ObjectMatch 分支跳过 Comparator。')).toBeVisible();
  expect(screen.getByRole('region', { name: '模型评分路径' })).toHaveTextContent('临时引导区内放行');
  expect(screen.getByRole('region', { name: '独立 AST 判定' })).toHaveTextContent('visibility eq');
  expect(screen.queryByText('非违规分数映射')).not.toBeInTheDocument();
});

test('legacy native JEV displays only the criterion text its renderer consumes', () => {
  const nativeBundle = {
    ...bundle, engineering_manifest: { ...bundle.engineering_manifest, graph: {
      ...bundle.engineering_manifest.graph,
      bindings: [{ stage: 'n06', io_version: 'M3.1/1',
        renderer_ref: { ...ref, asset_id: 'n06-stage1-joint-trial' } }],
    } },
  };
  render(<SceneNodePreviews compiled={{ bundle: nativeBundle, observation: coordinate } as unknown as Schema['SceneCompiledPreview']} />);
  fireEvent.click(screen.getByText('N06 判定与映射规则预览'));
  const model = screen.getByRole('region', { name: '模型评分路径' });
  expect(within(model).getByRole('region', { name: '原生 JEV 物理判据' })).toHaveTextContent('可见疑似越线');
  expect(model).not.toHaveTextContent(/引导区内放行|audit_log|operatorTrace|4306/);
  expect(screen.getByRole('region', { name: '独立 AST 判定' })).toHaveTextContent('visibility eq');
});

test('routing displays exact assignments for equal-count frames and distinct empty states', async () => {
  const deployed = { bundle_hash: 'bundle', source_snapshot_ref: ref } as Schema['CompiledBundle'];
  const deployment_digest = 'deployment';
  vi.spyOn(operations, 'list').mockResolvedValue({
    feedback_index_configured: true, attempts: [{ trace: {
      build: { bundle_digest: deployed.bundle_hash, release_ref: ref },
      binding: { outcome: { deployment_digest } },
    } }],
  } as unknown as Schema['OperationsCatalog']);
  const point = { deployment_digest, project: '测试区', point: '入口', records: [], unverifiable_ids: [] };
  const record = (execution_id: string, routing: unknown) => ({ execution_id, occurred_at: '2026-12-01T12:30:00Z', routing });
  const secondRule = { ...ruleRef, content_hash: 'sha256:' + bare };
  const sameCounts = { matched_rules: 1, routed_subject_assignments: 1, detected_subjects: 1 };
  vi.spyOn(operations, 'feedback').mockResolvedValue({ points: [
    { ...point, status: 'partial', unverifiable_ids: ['missing'], records: [
      record('A', { ...sameCounts, mode: 'subject', native_subject_gates: [{
        ...hidden, label: 'detected-person ' + bare, threshold: 0.7, margin: 0.05,
      }], matches: [{ rule_ref: ruleRef, subject_refs: [ref] }] }),
      record('B', { ...sameCounts, mode: 'rule_probability', subject_threshold: 0.4, rule_threshold: 0.5,
        matches: [{ rule_ref: secondRule, subject_refs: [questionRef] }] }),
      record('zero-hit', { ...sameCounts, matched_rules: 0, routed_subject_assignments: 0, matches: [] }),
    ] },
    { ...point, point: '无运行', status: 'zero' },
    { ...point, point: '断源', status: 'source_missing' },
  ] } as unknown as Schema['Feedback']);
  const { container } = render(<N02RoutingEvidence bundle={deployed} labels={{
    rule: (row) => row.content_hash === ruleRef.content_hash ? '过线巡检' : '停车巡检',
    subject: (row) => row.asset_id === ref.asset_id ? '行人' : '自行车',
  }} />);
  fireEvent.click(screen.getByText('查看已验证的运行分流'));
  fireEvent.change(await screen.findByLabelText('运行部署'), { target: { value: deployment_digest } });
  const frame = await screen.findByLabelText('运行帧');
  const select = (id: string) => fireEvent.change(frame, { target: { value: JSON.stringify([point.project, point.point, id]) } });
  select('A');
  expect(within(screen.getByRole('table')).getByText('过线巡检')).toBeVisible();
  expect(within(screen.getByRole('table')).getByText('行人')).toBeVisible();
  expect(screen.getByText(/门槛 0.7 · 裕量 0.05/)).toBeVisible();
  expect(visibleText(container)).not.toMatch(blacklist);
  select('B');
  expect(within(screen.getByRole('table')).getByText('停车巡检')).toBeVisible();
  expect(within(screen.getByRole('table')).getByText('自行车')).toBeVisible();
  expect(screen.getByText('0.5')).toBeVisible();
  expect(screen.queryByText('过线巡检')).not.toBeInTheDocument();
  select('zero-hit');
  expect(screen.getByText('有效回执 · 零规则命中。')).toBeVisible();
  select('missing');
  expect(screen.getByText(/此帧有索引记录/)).toBeVisible();
  expect(screen.getByText(/近七天无运行/)).toBeVisible();
  expect(screen.getByText(/运行来源未配置/)).toBeVisible();
  expect(visibleText(container)).not.toMatch(blacklist);
});
