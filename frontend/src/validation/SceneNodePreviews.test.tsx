import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test } from 'vitest';
import type { Schema } from '../api/workbench';
import { SceneNodePreviews, nodes } from './SceneNodePreviews';

afterEach(cleanup);

const hidden = {
  content_hash: 'sha256:' + 'e'.repeat(64), sha256: 'lock',
  asset_id: 'private-asset', asset_type: 'private-type', version: 'private-version',
  lifecycle_status: 'archived', metadata: { updated_at: 'injected' }, subject_id: 'private-subject',
  parent_subject_id: 'private-parent', created_at: 'injected', updated_at: 'injected',
};
const blacklist = /sha256|content_hash|asset_id|asset_type|\bversion\b|lifecycle_status|\bmetadata\b|subject_id|parent_subject_id|created_at|updated_at|private-asset|private-type|private-parent|private-subject/;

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
  right: { ...hidden, node_type: 'literal', value: '面部可见' },
};
const bundle = {
  ...hidden, active_category_ids: ['遮挡检测'],
  category_catalog: { entries: [{ ...hidden, category_id: '遮挡检测' }] },
  n04_plan: { question_catalog: { entries: [{ question_ref: questionRef, question_index: 0 }] } },
  n05_plan: { steps: [{ ...hidden, tool_ref: toolRef, tool_scope: 'OBJECT', input_binding: {
    ...hidden, geometry: { ...hidden, padding: 12 },
  }, dependency_template_step_ids: [], precondition_expression: null }] },
  rules: [{ ...hidden, category_id: '遮挡检测', question_bindings: [], compiled_ast: { ...hidden, rule_ref: ruleRef, ast: { root: ast } } }],
  ranking_policy: { ...hidden, top_k: 3, min_candidate_score: 0.65 },
  mapping_policy: { ...hidden, margin: 0.1, empty_ranking_non_violation_threshold: 0.81 },
  engineering_manifest: {
    ...hidden,
    image_quality_policy: { ...hidden, degraded_action: 'reject', minimum_resolution: [320, 240],
      minimum_usable_area_ratio: 0.35, allowed_blur_range: [0.1, 0.4], allowed_occlusion_ratio: 0.7 },
    selection: [{ ...hidden, rule_ref: ruleRef, category_id: '遮挡检测', applicable_subject_refs: [ref],
      violation_semantics: { ...hidden, when: '行人进入通道' }, candidate_definition: { ...hidden, when: '行人被遮挡' } }],
    prompts: [{ ...hidden, prompt: { ...hidden, purpose: 'n02_selection', mode: 'subject', subject_threshold: 0.42,
      rules: [{ ...hidden, label: 'pedestrian' }] } }],
    tool_capabilities: [{ ...hidden, tool_ref: toolRef }],
    graph: {
      execution_config: { ...hidden, timeout_ms: 6000 }, bindings: [
        { ...hidden, stage: 'n06', io_version: 'n06-coordinate-jev/1' },
        { ...hidden, stage: 'n05', slot_id: toolRef.asset_id },
      ],
      grounding_profiles: [{ ...hidden, subject_ref: ref,
        profile: { ...hidden, target_description: '步行的行人', terms: ['', 'walking person', null, 'pedestrian near gate'] } }],
    },
  },
};
const coordinate = {
  ...hidden, question_groups: [],
  system_prompt: '仅报告画面事实',
  coordinate_catalog: { Q000000: { ...hidden, target: '能否看清人脸', output: ['可见', '不可见'] }, metadata: hidden },
};
const visible = [
  ['320 × 240', '0.35', '降级时拦截'],
  ['行人进入通道', 'pedestrian', '0.42', '待 N02 执行回执'],
  ['步行的行人', 'walking person', 'pedestrian near gate'],
  ['仅报告画面事实', 'Q000000', '能否看清人脸', '不可见'],
  ['padding', '12', '6000 ms'],
  ['行人被遮挡', '问项 1.visibility eq', '面部可见', '0.81'],
];

test.each(nodes.map(([node, title], i) => [node, title, visible[i]] as const))(
  '%s opens the node business view while nested lock data stays hidden',
  (node, title, values) => {
    const compiled = { bundle, observation: coordinate } as unknown as Schema['SceneCompiledPreview'];
    const { container } = render(<SceneNodePreviews compiled={compiled} metadata={() =>
      <details><summary>技术元数据</summary><pre>{JSON.stringify(hidden)}</pre></details>} />);
    fireEvent.click(screen.getByText(title));
    const panel = container.querySelector(`[data-node="${node}"]`)!;
    expect(panel).toHaveAttribute('open');
    expect(panel.querySelector('details[open]')).toBeNull();
    const text = visibleText(panel);
    expect(text).not.toMatch(blacklist);
    values.forEach((value) => expect(text).toContain(value));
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
  expect(screen.queryByText('非违规分数映射')).not.toBeInTheDocument();
});
