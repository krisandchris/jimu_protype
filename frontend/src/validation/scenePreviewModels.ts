import { refKey } from '../algorithm/ast';
import type { Schema } from '../api/workbench';
import { objectFields, previewText, previewValue, strings } from '../previewFields';
import { ruleConditionPreview } from '../ruleConditionPreview';

type Bundle = Schema['CompiledBundle'];
type Snapshot = Schema['DeclarativeSnapshot'];
type Ref = Schema['AssetVersionRef'];
type AstNode = Schema['CompiledBundle']['rules'][number]['compiled_ast']['ast']['root'];

export function expressionPreview(node: AstNode, question?: (ref: Ref) => string | undefined): string {
  switch (node.node_type) {
    case 'binary': return `(${expressionPreview(node.left, question)} ${node.operator} ${expressionPreview(node.right, question)})`;
    case 'unary': return `${node.operator}(${expressionPreview(node.operand, question)})`;
    case 'array_literal': return `[${node.items.map((item) => expressionPreview(item, question)).join(', ')}]`;
    case 'literal': return node.value === null ? 'UNKNOWN' : JSON.stringify(previewValue(node.value));
    case 'fact_ref': {
      const fact = node.declaration.fact_ref;
      if (fact.source === 'tool') return `工具结果.${previewText(fact.fact_key)}`;
      if (fact.source === 'observation') return `${question?.(fact.question_ref) ?? '观察结果'}.${previewText(fact.field_key)}`;
      return '事实来源待解析';
    }
  }
}

function policyValue(value: unknown) {
  return typeof value === 'number' || typeof value === 'boolean' ? value
    : typeof value === 'string' ? previewText(value) : undefined;
}

export function scenePreviewModels(bundle: Bundle, snapshot?: Snapshot) {
  const manifest = bundle.engineering_manifest;
  const graph = 'graph' in manifest ? manifest : undefined;
  const quality = manifest.image_quality_policy;
  const subjectLabel = (ref: Ref) => {
    const asset = snapshot?.assets.find((asset) => asset.asset_type === 'subject'
      && refKey({ asset_id: asset.subject_id, version: asset.version, content_hash: asset.content_hash }) === refKey(ref));
    return asset?.asset_type === 'subject' && asset.name ? previewText(asset.name) : undefined;
  };
  const question = (ref: Ref) => {
    const entry = bundle.n04_plan.question_catalog.entries.find((row) => refKey(row.question_ref) === refKey(ref));
    return entry ? `问项 ${entry.question_index + 1}` : undefined;
  };
  const active = new Set(bundle.active_category_ids);
  const categoryName = (id: string) => {
    const row = bundle.category_catalog.entries.find((entry) => entry.category_id === id);
    return row ? previewText(row.category_id) : '';
  };
  const n06Binding = graph?.graph.bindings.find(({ stage }) => stage === 'n06');
  const n06Protocol = n06Binding?.io_version;
  const objectPath = n06Protocol === 'object-rule-match/v1' || n06Protocol === 'n06-coordinate-object-match/1';
  const master = graph?.prompts.filter(({ prompt }) => prompt.purpose === 'n02_selection') ?? [];
  const n02 = master.length === 1 ? master[0].prompt : undefined;
  const n02Binding = graph?.graph.bindings.find(({ stage }) => stage === 'n02');
  const n02Protocol = n02Binding?.io_version;
  const dualMode = n02Protocol === 'stage1-n02-selection/4';
  const ruleProbability = dualMode || n02Protocol === 'stage1-n02-selection/3'
    || (n02Protocol === 'stage1-n02-selection/2' && n02?.mode === 'rule_probability');
  const subjectRouting = dualMode
    || (n02Protocol === 'stage1-n02-selection/2' && n02?.mode === 'subject')
    || (n02Protocol === 'M3.1/1' && n02Binding?.renderer_ref?.asset_id === 'stage1-router-renderer');
  return {
    quality: {
      resolution: quality.minimum_resolution,
      usableArea: quality.minimum_usable_area_ratio,
      blur: quality.allowed_blur_range,
      occlusion: quality.allowed_occlusion_ratio,
      degraded: quality.degraded_action,
    },
    trigger: graph && {
      ruleProbability,
      subjectRouting,
      criteria: graph.selection.filter((row) => active.has(row.category_id)).map((row) => ({
        name: categoryName(row.category_id),
        candidate: ruleProbability ? ruleConditionPreview(row.candidate_definition) : undefined,
        subjects: row.applicable_subject_refs.map(subjectLabel),
      })),
      policy: n02 && {
        defaultMode: policyValue(n02.default_mode ?? n02.mode),
        modes: strings(n02.supported_modes),
        gates: strings(n02.eligible_reasons),
        subjectThreshold: policyValue(n02.subject_threshold),
        ruleThreshold: policyValue(n02.rule_threshold),
        labels: Array.isArray(n02.rules) ? n02.rules.flatMap((rule) => strings([objectFields(rule).label])) : [],
      },
    },
    grounding: graph?.graph.grounding_profiles.map(({ subject_ref, profile }) => ({
      businessLabel: subjectLabel(subject_ref),
      terms: strings(profile.terms),
      description: typeof profile.target_description === 'string' ? previewText(profile.target_description) : undefined,
    })),
    tools: bundle.n05_plan.steps.map((step) => {
      const installed = graph?.graph.bindings.some(({ stage, slot_id }) => stage === 'n05' && slot_id === step.tool_ref.asset_id);
      const cap = graph?.tool_capabilities.find(({ tool_ref }) => refKey(tool_ref) === refKey(step.tool_ref));
      const asset = snapshot?.assets.find((asset) => asset.asset_type === 'tool'
        && refKey({ asset_id: asset.tool_id, version: asset.version, content_hash: asset.content_hash }) === refKey(step.tool_ref));
      return {
        name: asset?.asset_type === 'tool' && asset.name ? previewText(asset.name) : undefined,
        args: previewValue(step.input_binding),
        condition: step.precondition_expression && previewValue(step.precondition_expression),
        scope: step.tool_scope,
        timeoutMs: installed && cap ? graph?.graph.execution_config.timeout_ms : undefined,
        inputsFromPrevious: step.dependency_template_step_ids.length,
      };
    }),
    judgment: {
      path: !n06Protocol ? 'unknown' : objectPath ? 'object' : 'jev',
      criterionMode: n06Binding?.renderer_ref?.asset_id === 'n06-stage1-joint-trial' ? 'native_when' : 'definition',
      categories: bundle.rules.filter((row) => active.has(row.category_id)).map((row) => ({
        name: categoryName(row.category_id),
        expression: expressionPreview(row.compiled_ast.ast.root, question),
        criterion: ruleConditionPreview(graph?.selection.find(
          (rule) => refKey(rule.rule_ref) === refKey(row.compiled_ast.rule_ref),
        )?.candidate_definition),
      })),
      threshold: bundle.ranking_policy.min_candidate_score,
      topK: bundle.ranking_policy.top_k,
      margin: bundle.mapping_policy.margin,
      emptyThreshold: bundle.mapping_policy.empty_ranking_non_violation_threshold,
    },
    routingLabels: {
      rule: (ref: Ref) => {
        const asset = snapshot?.assets.find((row) => row.asset_type === 'rule'
          && refKey({ asset_id: row.rule_id, version: row.version, content_hash: row.content_hash }) === refKey(ref));
        const rule = bundle.rules.find((row) => refKey(row.compiled_ast.rule_ref) === refKey(ref));
        if (asset?.asset_type === 'rule' && asset.name) {
          const duplicateName = snapshot?.assets.some((row) =>
            row.asset_type === 'rule' && row !== asset && row.name === asset.name);
          return previewText(duplicateName && rule ? `${asset.name} · ${rule.category_id}` : asset.name);
        }
        return rule ? categoryName(rule.category_id) : undefined;
      },
      subject: subjectLabel,
    },
  };
}
