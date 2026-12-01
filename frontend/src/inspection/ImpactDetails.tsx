import { useEffect, useState } from 'react';
import { scenes } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { refKey } from '../algorithm/ast';
import { AssetVersionRefChip } from '../components';
import { ObservationHostNotice } from '../capabilities/ObservationHostNotice';
import { EvaluationLink, evaluationTarget, metricNames, operatorLabels } from '../validation/evaluationLinks';
import type { OpenLink } from '../validation/evaluationLinks';
import { Table } from './common';
import type { ExactRef } from './common';

export function DiffLines({ lines, label }: { lines: string[]; label: string }) {
  return <pre className="inspection-diff" aria-label={label}>
    {lines.map((line, index) => {
      const style = line.startsWith('--- ') || line.startsWith('+++ ') || line.startsWith('@@') ? 'context'
        : line.startsWith('-') ? 'removed' : line.startsWith('+') ? 'added' : 'context';
      return <code className={style} key={index}>{line}{'\n'}</code>;
    })}
  </pre>;
}

const changes = { added: '新增', removed: '移除', modified: '修改', moved: '移动' };

function Field({ field }: { field: Schema['FieldChange']['before'] }) {
  if (!field) return '—';
  return <><strong>{field.name} · {field.data_type.kind}</strong>
    <div>{field.required ? '必填' : '可选'} · {field.nullable ? '可空' : '不可空'} · {field.unknown_allowed ? '允许 Unknown' : '禁止 Unknown'}</div>
    {!!field.enum_values?.length && <div>{field.enum_values.join(' / ')}</div>}
    {field.description && <div>{field.description}</div>}
    {!!field.nested_fields?.length && <details><summary>嵌套字段</summary>
      <ul>{field.nested_fields.map((nested) => <li key={nested.field_key}><code>{nested.field_key}</code> <Field field={nested} /></li>)}</ul>
    </details>}
  </>;
}

export function QuestionDetails({ data }: { data: Schema['InspectionDiff'] }) {
  const snippet = data.observation_diff;
  return <div className="inspection-split impact-detail-split">
    <section className="panel">
      <h2 className="inspection-table-heading">字段契约差异</h2>
      <Table name="字段契约差异" headings={['字段 / 变更', '基准版', '目标版']}>
        {data.fields.map((field) => <tr key={field.field_key}>
          <th scope="row"><code>{field.field_key}</code> · {changes[field.change]}</th>
          <td><Field field={field.before} /></td><td><Field field={field.after} /></td>
        </tr>)}
        {!data.fields.length && <tr><td colSpan={3}>输出字段无变化。</td></tr>}
      </Table>
    </section>
    <section className="panel inspection-body">
      <h2>提示词与模型片段</h2>
      <ObservationHostNotice />
      {snippet && <>
        <p>观察判据编排 · {snippet.before_character_count} → {snippet.after_character_count} 字（Unicode 码点）</p>
        {snippet.lines.length > 0 ? <details>
          <summary>查看模型片段行级 Diff</summary>
          <DiffLines label="模型片段行级差异" lines={snippet.lines} />
        </details> : <p>观察判据编排文字无变化。</p>}
      </>}
      {!!data.diff.prompt_diff.length && <details>
        <summary>查看已保存提示词行级 Diff</summary>
        <DiffLines label="结构化提示词行级差异" lines={data.diff.prompt_diff} />
      </details>}
      {!data.diff.prompt_diff.length && <p>已保存提示词无变化。</p>}
    </section>
  </div>;
}

const groundingSource = {
  declaration: '精确主体声明', historical_profile: '历史定位 Profile', missing: '该版本无可用词条来源',
  unavailable: '历史定位 Profile 不可核验',
};

export function SubjectDetails({ data }: { data: Schema['SubjectDiff'] }) {
  return <>
    <div className="inspection-split impact-detail-split">
      {([['基准版', data.before], ['目标版', data.after]] as const).map(([label, side]) =>
        <section className="panel inspection-body" key={label}>
          <h2>{label} · 主体语义与词条</h2>
          <p>{side.subject_type} · 上级主体 {side.parent_subject_id ?? '—'}</p>
          <p>{side.description}</p>
          <p>{groundingSource[side.source]} <AssetVersionRefChip value={side.ref} kind="subject" /></p>
          {side.profile_digest && <code>{side.profile_digest}</code>}
          {side.terms && <details><summary>查看有序词串（{side.terms.length} 条）</summary><p>{side.terms.join(', ')}</p></details>}
        </section>)}
    </div>
    <section className="panel">
      <h2 className="inspection-table-heading">有序词条变化</h2>
      <Table name="有序词条变化" headings={['检测词', '变更', '基准位置', '目标位置']}>
        {data.terms?.map((term) => <tr key={term.term}>
          <th scope="row">{term.term}</th><td>{changes[term.change]}</td>
          <td>{term.before_index === null ? '—' : term.before_index + 1}</td>
          <td>{term.after_index === null ? '—' : term.after_index + 1}</td>
        </tr>)}
        {!data.terms?.length && <tr><td colSpan={4}>{data.terms === null
          ? '至少一侧词条来源缺失或不可核验，无法计算增删或移动。' : '词条及顺序无变化。'}</td></tr>}
      </Table>
    </section>
  </>;
}

type ASTNode = NonNullable<Schema['ASTChange']['before']>;
function Node({ node }: { node?: ASTNode | null }) {
  if (!node) return '—';
  switch (node.node_type) {
    case 'binary':
    case 'unary':
      return <code>{node.operator}</code>;
    case 'fact_ref': {
      const fact = node.declaration.fact_ref;
      return <>{fact.source === 'observation'
        ? <AssetVersionRefChip value={fact.question_ref} kind="question" />
        : <AssetVersionRefChip value={fact.tool_ref} kind="tool" />}
        <code>{fact.source === 'observation' ? fact.field_key : fact.fact_key}</code>
        {' · '}{node.declaration.required ? 'Required' : 'Optional'}
      </>;
    }
    case 'array_literal':
      return <code>{node.items.length} 项 · {node.element_type.kind}</code>;
    case 'literal':
      return <code>{JSON.stringify(node.value)}</code>;
  }
}

function RuleDependencies({ side, label, guards, optional }: {
  side: Schema['RuleSide']; label: string; guards: string[]; optional: string[];
}) {
  return <section className="panel inspection-body">
    <h2>{label} · 类别与依赖</h2>
    <p><strong>{side.category.name}</strong> · <code>{side.category.category_id}</code> · {side.category.target_kinds.join('、')}</p>
    <p>{side.category.description}</p>
    <details><summary>违规语义</summary><pre className="inspection-diff">{JSON.stringify(side.violation_semantics, null, 2)}</pre></details>
    <details><summary>适用主体、问项与工具引用</summary>
      <ul>
        {side.subjects.map((ref) => <li key={refKey(ref)}><AssetVersionRefChip kind="subject" value={ref} /></li>)}
        {side.questions.map((row, index) => <li key={index}><AssetVersionRefChip kind="question" value={row.question_ref} />
          {' · '}{row.target_scope} · {row.required ? 'Required' : 'Optional'}</li>)}
        {side.tools.map((row) => <li key={row.step_key}><AssetVersionRefChip kind="tool" value={row.tool_ref} />
          {' · '}{row.step_key} · {row.tool_scope}</li>)}
      </ul>
    </details>
    <p>空值 / 不适用保护 <code>{guards.join('、') || '无显式节点'}</code></p>
    <p>可进入 Unknown 的可选事实 <code>{optional.join('、') || '无可选引用'}</code></p>
  </section>;
}

export function RuleDetails({ data, before, after, open }: {
  data: Schema['RuleDiff']; before: ExactRef; after: ExactRef; open: OpenLink;
}) {
  const reports = data.evaluations;
  return <>
    <div className="inspection-split impact-detail-split">
      <RuleDependencies side={data.before} label="基准版" guards={data.before_unknown_tests} optional={data.before_optional_facts} />
      <RuleDependencies side={data.after} label="目标版" guards={data.after_unknown_tests} optional={data.after_optional_facts} />
    </div>
    <section className="panel">
      <h2 className="inspection-table-heading">判定 AST 节点差异</h2>
      <Table name="判定 AST 节点差异" headings={['节点路径', '基准版', '目标版']}>
        {data.ast_changes.map((node) => <tr key={node.path}><th scope="row"><code>{node.path}</code></th>
          <td><Node node={node.before} /></td><td><Node node={node.after} /></td></tr>)}
        {!data.ast_changes.length && <tr><td colSpan={3}>判定 AST 无变化。</td></tr>}
      </Table>
    </section>
    <section className="panel inspection-body">
      <h2>同数据集与评测策略的离线报告</h2>
      {!reports.pairs.length && <p>{!reports.before_reports.length || !reports.after_reports.length
        ? `可核验报告 · 基准 ${reports.before_reports.length} 份 · 目标 ${reports.after_reports.length} 份，无法比较。`
        : '双侧有报告，缺少数据集与策略均相同的报告组合。'}</p>}
      {!!reports.unavailable_reports.length && <p>报告库中有 {reports.unavailable_reports.length} 份损坏报告，无法确认其来源。</p>}
      {reports.pairs.map((pair) =>
        <details key={refKey(pair.before.report_ref)}><summary>{pair.dataset_ref.asset_id}@{pair.dataset_ref.version} · {pair.policy_version}</summary>
          <div className="inspection-actions">
            <AssetVersionRefChip kind="dataset" value={pair.dataset_ref} />
            <EvaluationLink open={open} target={evaluationTarget('rule', { ref: before, dataset: pair.dataset_ref, report: pair.before.report_ref })}>查看基准报告</EvaluationLink>
            <EvaluationLink open={open} target={evaluationTarget('rule', { ref: after, dataset: pair.dataset_ref, report: pair.after.report_ref })}>查看目标报告</EvaluationLink>
          </div>
          <Table name="可比评测指标" headings={['指标', '条件', '基准实测', '目标实测']}>
            {pair.before.metrics.map((metric) => {
              const target = pair.after.metrics.find((row) => row.metric === metric.metric);
              return <tr key={metric.metric}><th scope="row">{metricNames[metric.metric]}</th>
                <td>{metric.enabled ? `${operatorLabels[metric.operator]} ${metric.threshold}` : '未启用'}</td>
                <td>{metric.measured ?? '—'} · {metric.conclusion}</td><td>{target?.measured ?? '—'} · {target?.conclusion}</td>
              </tr>;
            })}
          </Table>
        </details>)}
    </section>
  </>;
}

function BundleComparison({ data, before, after }: { data: Schema['ScenarioDiff']; before: ExactRef; after: ExactRef }) {
  const [left, setLeft] = useState('');
  const [right, setRight] = useState('');
  const [opened, setOpened] = useState(false);
  const [result, setResult] = useState<{ key: string; sources?: Schema['SceneCompiledPreview'][]; error?: string }>();
  const key = JSON.stringify([left, right]);
  useEffect(() => {
    if (!opened || !left || !right) return;
    const controller = new AbortController();
    const refs = [before, after];
    const digests = [left, right];
    void Promise.all(refs.map((ref, i) => scenes.compiledPreview({ release_ref: ref, bundle_digest: digests[i] }, controller.signal)))
      .then((sources) => {
        if (controller.signal.aborted) return;
        if (sources.some((source, i) => refKey(source.release_ref) !== refKey(refs[i]) ||
          refKey(source.bundle.source_snapshot_ref) !== refKey(refs[i]) || source.bundle.bundle_hash !== digests[i] ||
          source.observation.bundle_hash !== digests[i])) throw new Error('N04 回执与所选场景及 Bundle 不一致。');
        setResult({ key, sources });
      })
      .catch((err: unknown) => { if (!controller.signal.aborted) setResult({ key, error: String(err) }); });
    return () => controller.abort();
  }, [opened, left, right, before, after, key]);
  const current = result?.key === key ? result : undefined;

  return <section className="panel inspection-body">
    <h2>N04 联合载荷对比</h2>
    <div className="inspection-actions">
      <label>基准 Bundle <select value={left} onChange={(event) => { setResult(undefined); setLeft(event.target.value); }} disabled={!data.before.bundles.length}>
        <option value="">{data.before.bundles.length ? '选择精确摘要' : '该侧无编译产物'}</option>
        {data.before.bundles.map((bundle) => <option key={bundle}>{bundle}</option>)}
      </select></label>
      <label>目标 Bundle <select value={right} onChange={(event) => { setResult(undefined); setRight(event.target.value); }} disabled={!data.after.bundles.length}>
        <option value="">{data.after.bundles.length ? '选择精确摘要' : '该侧无编译产物'}</option>
        {data.after.bundles.map((bundle) => <option key={bundle}>{bundle}</option>)}
      </select></label>
    </div>
    {(!data.before.bundles.length || !data.after.bundles.length) && <p>至少一侧无精确编译产物，无法比较联合载荷。</p>}
    <details onToggle={(event) => setOpened(event.currentTarget.open)}>
      <summary>查看两侧 N04 载荷</summary>
      {opened && (!left || !right) && <p>请选择两侧各自的精确 Bundle。</p>}
      {opened && left && right && !current && <p role="status">正在读取精确联合载荷…</p>}
      {opened && current?.error && <p role="alert" className="validation-error">{current.error}</p>}
      {opened && current?.sources && <>
        <p>{current.sources[0].observation.character_count} → {current.sources[1].observation.character_count} 字（Unicode 码点） · {
          current.sources[0].observation.text === current.sources[1].observation.text ? '联合载荷文字无变化' : '联合载荷文字有变化'}</p>
        <div className="inspection-split impact-detail-split">
          {current.sources.map(({ observation }, i) => <div key={i} className="inspection-body">
            <h3>{i ? '目标版' : '基准版'}</h3><code>{observation.bundle_hash}</code>
            <pre className="inspection-diff">{observation.text}</pre>
          </div>)}
        </div>
      </>}
    </details>
  </section>;
}

export function ScenarioDetails({ data, before, after, open }: { data: Schema['ScenarioDiff']; before: ExactRef; after: ExactRef; open: OpenLink }) {
  return <>
    <section className="panel">
      <h2 className="inspection-table-heading">场景规则启停</h2>
      <Table name="场景规则启停" headings={['类别', '基准版', '目标版']}>
        {data.rules.map((rule) => <tr key={rule.category_id}><th scope="row"><code>{rule.category_id}</code></th>
          <td>{rule.before && <AssetVersionRefChip kind="rule" value={rule.before} />}{rule.before_enabled === null ? '—' : rule.before_enabled ? '启用' : '停用'}</td>
          <td>{rule.after && <AssetVersionRefChip kind="rule" value={rule.after} />}{rule.after_enabled === null ? '—' : rule.after_enabled ? '启用' : '停用'}</td>
        </tr>)}
      </Table>
    </section>
    <div className="inspection-split impact-detail-split">
      {([['基准版', data.before], ['目标版', data.after]] as const).map(([label, side]) =>
        <section className="panel inspection-body" key={label}>
          <h2>{label} · 策略锁与独立设备关联</h2>
          <div className="inspection-actions">
            <AssetVersionRefChip kind="ranking_policy" value={side.policy_lock.ranking_policy_ref} />
            <AssetVersionRefChip kind="mapping_policy" value={side.policy_lock.mapping_policy_ref} />
          </div>
          <p>{side.device ? <>设备 <code>{side.device.device_id}</code></> : '该精确版本无设备关联记录。'}</p>
          <details><summary>查看锁定资产与签发评测来源</summary>
            <div className="inspection-actions">{([
              ['subject', side.subjects], ['question', side.questions], ['tool', side.tools],
              ['prompt_master', side.prompt_masters], ['shared_component', side.components],
            ] as const).flatMap(([kind, refs]) => refs.map((ref) => <AssetVersionRefChip key={refKey(ref)} kind={kind} value={ref} />))}</div>
            {side.evaluation_lock ? <>
              <p>签发评测锁 <code>{side.evaluation_lock.selection_digest}</code></p>
              {side.evaluation_lock.selections.map((row) =>
                <EvaluationLink open={open} key={refKey(row.report_ref)} target={evaluationTarget('rule', { ref: row.rule_ref, report: row.report_ref })}>
                  {row.rule_ref.asset_id}@{row.rule_ref.version} · 报告 {row.report_ref.content_hash.slice(-10)}
                </EvaluationLink>)}
            </> : <p>该精确版本无锁定评测报告。</p>}
          </details>
        </section>)}
    </div>
    <BundleComparison data={data} before={before} after={after} />
  </>;
}
