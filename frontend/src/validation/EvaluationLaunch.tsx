import { useEffect, useId, useRef, useState } from 'react';
import { Play } from 'lucide-react';
import { evaluations } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { AssetVersionRefChip, SegmentedControl } from '../components';
import { refKey } from '../algorithm/ast';
import { EvaluationLink, evaluationSourceError, evaluationTarget, matchesLink, metricNames, selectionKey, unsupported } from './evaluationLinks';
import type { EvalLink, OpenLink } from './evaluationLinks';

type Threshold = Schema['MetricThreshold'];
type MetricDraft = Omit<Threshold, 'threshold'> & { threshold: string };
type Kind = NonNullable<EvalLink['kind']>;
type Input = {
  report: Pick<Schema['EvaluationReport'], 'selection' | 'dataset' | 'target_name' | 'sample_count'>;
  evidence_source: string;
  replay?: boolean;
};
const kinds = [
  { value: 'rule', label: '算法评测' }, { value: 'question', label: '观察问题 N04' },
  { value: 'subject', label: '观察主体 N03' }, { value: 'tool', label: '扩展工具 N05' },
] as const;
const names = Object.keys(metricNames) as Threshold['metric'][];

function targetKey({ target_ref, field_key }: Schema['EvaluationSelection']) {
  return JSON.stringify([refKey(target_ref), field_key ?? null]);
}

export function EvaluationLaunch({ link, open }: { link?: EvalLink; open: OpenLink }) {
  const [kind, setKind] = useState<Kind>(link?.kind ?? 'rule');
  const [entries, setEntries] = useState<Input[]>([]);
  const [target, setTarget] = useState('');
  const [dataset, setDataset] = useState('');
  const [metrics, setMetrics] = useState<MetricDraft[]>([]);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [error, setError] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const inFlight = useRef(false);
  const mounted = useRef(false);
  const messageId = useId();

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  useEffect(() => {
    if (kind === 'subject' || kind === 'tool') return;
    let active = true;
    void Promise.allSettled([
      evaluations.inputs(kind),
      kind === 'rule' ? evaluations.replays() : Promise.resolve([]),
    ]).then(([legacy, replay]) => {
      if (!active) return;
      if (legacy.status === 'rejected' && replay.status === 'rejected')
        throw legacy.reason;
      const rows: Input[] = [
        ...(legacy.status === 'fulfilled' ? legacy.value : []),
        ...(replay.status === 'fulfilled' ? replay.value.map((report) => ({
          report, evidence_source: '后端逐目标执行冻结版本的规则', replay: true,
        })) : []),
      ];
      setEntries(rows);
      if ((link?.ref || link?.dataset) && (!link.kind || link.kind === kind)) {
        const matches = rows.filter(({ report }) => matchesLink(report.selection, link));
        const targets = new Set(matches.map(({ report }) => targetKey(report.selection)));
        if (targets.size === 1) setTarget(targetKey(matches[0].report.selection));
        if (matches.length === 1 && (link.dataset || matches[0].replay)) setDataset(selectionKey(matches[0].report.selection));
        if (!matches.length) setLoadError('该精确资产、字段或数据集暂无已登记的标签与观测。');
      }
      if (legacy.status === 'rejected' || replay.status === 'rejected')
        setLoadError(legacy.status === 'rejected' ? evaluationSourceError(kind, legacy.reason) : '规则回放目录无法读取。');
    }).catch((reason: unknown) => { if (active) setLoadError(evaluationSourceError(kind, reason)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [kind, link]);

  const choices = entries.filter(({ report }) => targetKey(report.selection) === target);
  const targets = new Map(entries.map(({ report }) => [targetKey(report.selection), report]));
  const input = choices.find(({ report }) => selectionKey(report.selection) === dataset);
  const nextMetric = names.find((metric) => !metrics.some((row) => row.metric === metric));
  const validNumber = ({ threshold }: MetricDraft) => threshold.trim() !== '' && Number.isFinite(Number(threshold))
    && Number(threshold) >= 0 && Number(threshold) <= 1;
  const validation = !metrics.some((row) => row.enabled) ? '请至少启用一项适用指标。'
    : new Set(metrics.map((row) => row.metric)).size !== metrics.length ? '同一指标只能配置一次。'
      : !metrics.every(validNumber) ? '阈值必须是 0 到 1 的数值。' : '';

  function changeKind(next: Kind) {
    if (next === kind) return;
    setKind(next);
    setEntries([]);
    setTarget('');
    setDataset('');
    setMetrics([]);
    setSubmitted(false);
    setLoadError('');
    setError('');
    setLoading(true);
  }

  function updateMetric(index: number, change: Partial<MetricDraft>) {
    setMetrics((rows) => rows.map((row, i) => i === index ? { ...row, ...change } : row));
  }

  async function submit() {
    if (inFlight.current) return;
    setSubmitted(true);
    setError('');
    if (!input || validation) return;
    inFlight.current = true;
    setRunning(true);
    try {
      const { report: { selection } } = input;
      const execute = input.replay ? evaluations.replay : evaluations.rescore;
      const result = await execute({
        selection,
        metrics: metrics.map((row) => ({ ...row, threshold: Number(row.threshold) })),
      });
      if (mounted.current) open(evaluationTarget(selection.kind, {
        kind: selection.kind, ref: selection.target_ref, dataset: selection.dataset_ref,
        field: selection.field_key ?? undefined, report: result.ref,
      }));
    } catch (reason) {
      if (mounted.current) setError(String(reason));
    } finally {
      inFlight.current = false;
      if (mounted.current) setRunning(false);
    }
  }

  return <section className="panel validation-pad">
    <h2>选择评测对象与测试数据集</h2>
    <p className="validation-muted">可运行已登记的规则回放，或重算现有标签与观测配对。</p>
    <fieldset disabled={running} className="evaluation-choice">
      <legend className="sr-only">评测对象类型</legend>
      <SegmentedControl label="评测对象类型" options={kinds} value={kind} select={changeKind} />
    </fieldset>
    {kind === 'subject' || kind === 'tool' ? <p role="status">{unsupported[kind]}</p> :
      <form className="validation-form" noValidate onSubmit={(event) => { event.preventDefault(); void submit(); }}>
        <fieldset disabled={running || loading} className="evaluation-choice">
          <legend className="sr-only">受评版本和离线数据</legend>
          <div className="evaluation-form-grid">
            <label>受评资产版本{kind === 'question' ? '与布尔字段' : ''}
              <select value={target} onChange={(event) => { setTarget(event.target.value); setDataset(''); setLoadError(''); }}>
                <option value="">选择精确版本</option>
                {[...targets].map(([key, report]) => <option key={key} value={key}>
                  {report.target_name} · {report.selection.target_ref.asset_id}@{report.selection.target_ref.version}
                  {report.selection.field_key ? ' · ' + report.selection.field_key : ''}
                  {' · ' + report.selection.target_ref.content_hash.slice(-10)}
                </option>)}
              </select>
            </label>
            <label>测试数据集版本
              <select disabled={!target} value={dataset} onChange={(event) => setDataset(event.target.value)}>
                <option value="">选择精确数据集</option>
                {choices.map(({ report }) => <option key={selectionKey(report.selection)} value={selectionKey(report.selection)}>
                  {report.dataset.name} · {report.dataset.ref.asset_id}@{report.dataset.ref.version}
                  {' · ' + report.dataset.ref.content_hash.slice(-10)}
                </option>)}
              </select>
            </label>
          </div>
        </fieldset>
        {loading && <p role="status">正在读取已登记证据…</p>}
        {loadError && <p role="alert" className="validation-error">{loadError}</p>}
        {!loading && !entries.length && !loadError && <p role="status">当前没有已登记的标签与观测。</p>}
        {input && <div className="validation-report-source">
          <div className="validation-inline">
            <AssetVersionRefChip value={input.report.selection.target_ref} kind={kind} />
            <AssetVersionRefChip value={input.report.dataset.ref} kind="dataset" />
            <span>{input.report.sample_count} 个样本 · {input.evidence_source}</span>
          </div>
          <p>目录来源 · {input.report.dataset.source}</p>
        </div>}
        <fieldset disabled={running} className="evaluation-policy" aria-describedby={submitted && validation ? messageId : undefined}>
          <legend>门禁指标与阈值</legend>
          <p className="validation-muted">阈值取 0 至 1。发布仍需同时通过已登记的 P/R 门禁。</p>
          {metrics.map((row, index) => <div className="evaluation-metric-row" key={index}>
            <label>指标
              <select value={row.metric} onChange={(event) => updateMetric(index, { metric: event.target.value as Threshold['metric'] })}>
                {names.map((name) => <option key={name} value={name} disabled={row.metric !== name && metrics.some((item) => item.metric === name)}>{metricNames[name]}</option>)}
              </select>
            </label>
            <label>运算符
              <select value={row.operator} onChange={(event) => updateMetric(index, { operator: event.target.value as Threshold['operator'] })}>
                <option value="gte">≥</option><option value="lte">≤</option>
              </select>
            </label>
            <label>阈值
              <input type="number" min={0} max={1} step="any" aria-invalid={submitted && !validNumber(row) || undefined}
                aria-describedby={submitted && !validNumber(row) ? messageId : undefined}
                value={row.threshold} onChange={(event) => updateMetric(index, { threshold: event.target.value })} />
            </label>
            <label className="evaluation-checkbox"><input type="checkbox" checked={row.enabled}
              aria-label={`启用${metricNames[row.metric]}`}
              onChange={(event) => updateMetric(index, { enabled: event.target.checked })} />启用</label>
            <button type="button" className="soft-btn" aria-label={`移除${metricNames[row.metric]}`}
              onClick={() => setMetrics((rows) => rows.filter((_, i) => i !== index))}>移除</button>
          </div>)}
          <div><button type="button" className="soft-btn" disabled={!nextMetric} onClick={() => {
            if (nextMetric) setMetrics((rows) => [...rows, { metric: nextMetric, operator: nextMetric === 'unknown_rate' ? 'lte' : 'gte', threshold: '', enabled: true }]);
          }}>添加指标</button></div>
          {submitted && validation && <p id={messageId} role="alert" className="validation-error">{validation}</p>}
        </fieldset>
        {error && <p role="alert" className="validation-error">{error}</p>}
        <div className="validation-inline">
          <button type="submit" className="primary-btn" disabled={!input || running}><Play aria-hidden="true" />
            {running ? '正在执行并保存…' : input?.replay ? '执行规则回放并保存报告' : '重算已登记证据'}</button>
          <EvaluationLink target={evaluationTarget('datasets', { dataset: input?.report.dataset.ref })} open={open}>查看测试数据管理</EvaluationLink>
        </div>
      </form>}
  </section>;
}
