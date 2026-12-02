import { useEffect, useState } from 'react';
import { corruptReportMessage, evaluations, isAvailableReport } from '../api/workbench';
import type { Schema } from '../api/workbench';
import type { Crumb } from '../TopBar';
import type { EvaluationBlock, EvaluationPage } from '../inspection/common';
import { EvaluationLink, evaluationSourceError, evaluationTarget, matchesLink, metricNames, operatorLabels, selectionKey, unsupported } from './evaluationLinks';
import type { EvalLink, OpenLink } from './evaluationLinks';
import { EvaluationLaunch } from './EvaluationLaunch';
import { EvaluationDatasets } from './EvaluationDatasets';
import { AssetVersionRefChip, ListSearch, matchesSearch, SegmentedControl } from '../components';
import { refKey } from '../algorithm/ast';
import { percent } from '../GateResult';
import './validation.css';

type Report = Schema['EvaluationReport'];
type Kind = Report['selection']['kind'];
type Filter = 'ALL' | Schema['CaseDetail']['kind'];
const filters = [{ value: 'ALL', label: '全部' }, ...(['FP', 'FN', 'UNKNOWN'] as const).map((value) => ({ value, label: value }))] as const;
const labels = { true: '是', false: '否', unknown: '未知' } as const;
const statusText = { passed: '达标', failed: '未达标', missing: '缺少证据' } as const;
const time = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'medium' });

function reportKey({ selection }: Report) {
  return selectionKey(selection);
}

function reportLabel(report: Report) {
  return report.selection.field_key
    ? `${report.target_name} · ${report.selection.field_key}`
    : report.target_name;
}

function Metrics({ report }: { report: Report }) {
  return (
    <div className="validation-metrics">
      {[
        ['精确率', report.precision, `门槛 ≥ ${percent(report.minimum_precision)}`],
        ['召回率', report.recall, `门槛 ≥ ${percent(report.minimum_recall)}`],
        ['无法判断率', report.unknown_rate, '按全部观测计'],
        ['综合 F1', report.f1, '精确率与召回率'],
      ].map(([label, value, note]) => (
        <div key={label} className="validation-stat">
          <div>{label}</div>
          <strong>{percent(typeof value === 'number' ? value : null)}</strong>
          <small>{note}</small>
        </div>
      ))}
    </div>
  );
}

function Cases({ report }: { report: Report }) {
  const [filter, setFilter] = useState<Filter>('ALL');
  const cases = report.cases.filter((sample) => filter === 'ALL' || sample.kind === filter);
  return (
    <section className="panel validation-pad" aria-label="Bad Case 与 Unknown 抽检">
      <div className="validation-row">
        <h2>Bad Case 与 Unknown 抽检（{cases.length}）</h2>
        <SegmentedControl label="样本筛选" options={filters} value={filter} select={setFilter} />
      </div>
      {cases.length ? (
        <div className="validation-table" role="region" aria-label="抽检样本" tabIndex={0}>
          <table>
            <thead><tr>{['样本', '类型', '真值', '观测'].map((label) => <th scope="col" key={label}>{label}</th>)}</tr></thead>
            <tbody>{cases.map((sample) => (
              <tr key={sample.sample_id}>
                <th scope="row"><code>{sample.sample_id}</code></th>
                <td><span className={'validation-tag case-' + sample.kind}>{sample.kind}</span></td>
                <td>{labels[sample.expected]}</td>
                <td>{labels[sample.observed]}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      ) : <p className="validation-muted">当前筛选没有异常样本。</p>}
    </section>
  );
}

function ReportDetail({ report, stored, evidenceSource, open }: { report: Report; stored?: Schema['StoredEvaluation']; evidenceSource: string; open: OpenLink }) {
  const { selection, dataset } = report;
  const snapshot = stored?.snapshot;
  const replay = snapshot?.evidence_source.startsWith('WP-A1 已登记目标观察回放 · ');
  return (
    <div className="validation-stack">
      <section className="panel validation-pad" aria-label="离线评测报告">
        <div className="validation-row validation-divider">
          <div className="validation-inline">
            <h2>{report.target_name}</h2>
            <AssetVersionRefChip value={selection.target_ref} kind={selection.kind} />
            {selection.field_key && <code className="validation-code">{selection.field_key}</code>}
          </div>
          <span className={'validation-tag ' + report.status}>{stored ? '登记 P/R · ' : ''}{statusText[report.status]}</span>
        </div>
        <div className="validation-report-source">
          <div className="validation-inline">
            <strong>{dataset.name}</strong>
            <AssetVersionRefChip value={dataset.ref} kind="dataset" />
            <span className="tabular-nums">{report.sample_count} 个样本 · {report.truth_known_count} 个有真值</span>
          </div>
          <p>{dataset.scope}</p>
          <p>来源 · {dataset.source}</p>
          <details><summary>报告摘要</summary><code className="validation-digest">{report.evidence_digest}</code></details>
          <p>标签与观测来源 · {evidenceSource}</p>
          {snapshot && <p role="status" className="validation-complete">{replay ? '已运行规则并保存' : '已重算并保存'} · {time.format(new Date(snapshot.evaluated_at))}</p>}
          <div className="validation-inline">
            {!replay && <EvaluationLink target={evaluationTarget("datasets", { dataset: dataset.ref })} open={open}>查看数据集来源</EvaluationLink>}
            <EvaluationLink target={selection.kind === "rule" ? { page: "算法工作台", ref: selection.target_ref } : { page: "能力中心", ref: selection.target_ref }} open={open}>查看受评资产</EvaluationLink>
            <EvaluationLink target={evaluationTarget("launch", { ref: selection.target_ref, dataset: dataset.ref, kind: selection.kind, field: selection.field_key ?? undefined })} open={open}>{replay ? '打开规则回放' : '重算此证据'}</EvaluationLink>
            {stored && selection.kind === 'rule' && report.status === 'passed' && snapshot?.gate_status === 'passed' &&
              <EvaluationLink target={{ page: '场景与发布', report: stored.ref }} open={open}>加入场景草稿</EvaluationLink>}
          </div>
        </div>
        <Metrics report={report} />
        {stored && <Policy stored={stored} />}
      </section>
      <Confusion report={report} />
      <Cases key={stored ? refKey(stored.ref) : reportKey(report)} report={report} />
    </div>
  );
}

function Confusion({ report }: { report: Report }) {
  const categories = ['true', 'false', 'unknown'] as const;
  return <section className="panel validation-pad">
    <h2>真值与观测分布</h2>
    <div className="validation-table" role="region" aria-label="混淆矩阵" tabIndex={0}>
      <table>
        <thead><tr><th scope="col">真值＼观测</th>{categories.map((label) => <th key={label} scope="col">{labels[label]}</th>)}</tr></thead>
        <tbody>{categories.map((truth) => <tr key={truth}>
          <th scope="row">{labels[truth]}</th>
          {categories.map((prediction) => <td key={prediction}>{report.confusion.find(
            (cell) => cell.expected === truth && cell.observed === prediction,
          )?.count ?? '—'}</td>)}
        </tr>)}</tbody>
      </table>
    </div>
  </section>;
}

const conclusions = { passed: '达标', failed: '未达标', uncomputable: '无法计算', disabled: '未启用' } as const;

function Policy({ stored }: { stored: Schema['StoredEvaluation'] }) {
  const { snapshot } = stored;
  return <section className="validation-stack">
    <div className="validation-row">
      <h2>本次门禁快照</h2><span className={'validation-tag ' + snapshot.gate_status}>{statusText[snapshot.gate_status]}</span>
    </div>
    <div className="validation-table" role="region" aria-label="锁定的门禁指标" tabIndex={0}>
      <table>
        <thead><tr>{['指标', '判定条件', '启用', '实测值', '结论'].map((label) => <th key={label} scope="col">{label}</th>)}</tr></thead>
        <tbody>{snapshot.metrics.map((row) => <tr key={row.metric}>
          <th scope="row">{metricNames[row.metric]}</th>
          <td>{operatorLabels[row.operator]} {row.threshold}</td>
          <td>{row.enabled ? '已启用' : '已停用'}</td><td>{row.measured ?? '无法计算'}</td><td>{conclusions[row.conclusion]}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <details className="validation-muted"><summary>精确报告引用与评测策略</summary>
      <p><code>{stored.ref.asset_id}@{stored.ref.version} · {stored.ref.content_hash}</code></p>
      <p><code>{snapshot.policy_version}</code></p>
      <p>{snapshot.report.selection.kind === 'rule'
        ? '发布时须显式选择算法报告，并同时核对已登记证据的 P/R 门禁。'
        : '此报告适用于 N04 布尔字段评测。场景发布使用算法报告。'}</p>
    </details>
  </section>;
}

const blockKinds: { kind: EvaluationBlock; label: string }[] = [
  { kind: 'question', label: '问题 N04' }, { kind: 'subject', label: '主体 N03' }, { kind: 'tool', label: '工具 N05' },
];

function Results({ view, link, open, query, setQuery }: {
  view: Kind; link?: EvalLink; open: OpenLink; query: string; setQuery: (value: string) => void;
}) {
  const kind = view === 'rule' ? 'rule' : link?.kind === 'subject' || link?.kind === 'tool' ? link.kind : 'question';
  const [inputs, setInputs] = useState<Schema['EvaluationInput'][]>([]);
  const [reports, setReports] = useState<(Schema['StoredEvaluation'] | Schema['CorruptEvaluationReport'])[]>([]);
  const [stored, setStored] = useState<Schema['StoredEvaluation']>();
  const [loading, setLoading] = useState(true);
  const [errors, setErrors] = useState<string[]>([]);

  useEffect(() => {
    if (kind === 'subject' || kind === 'tool') return;
    let active = true;
    const tasks = [
      evaluations.inputs(kind).then((rows) => { if (active) setInputs(rows); })
        .catch((reason: unknown) => { throw new Error(evaluationSourceError(kind, reason)); }),
      evaluations.reports(kind).then((rows) => { if (active) setReports(rows); }),
      ...(link?.report ? [evaluations.read(link.report).then((row) => {
        if (row.snapshot.report.selection.kind !== kind || !matchesLink(row.snapshot.report.selection, link))
          throw new Error('报告与所选精确资产、数据集或字段不符。');
        if (active) setStored(row);
      })] : []),
    ];
    void Promise.allSettled(tasks).then((outcomes) => {
      if (!active) return;
      setErrors(outcomes.flatMap((outcome) => outcome.status === 'rejected' ? [String(outcome.reason)] : []));
      setLoading(false);
    });
    return () => { active = false; };
  }, [kind, link]);

  const match = (report: Report) => matchesSearch(query, reportLabel(report), report.dataset.name,
    report.selection.target_ref.asset_id, report.selection.target_ref.version,
    report.dataset.ref.asset_id, report.dataset.ref.version);
  const matchingInputs = inputs.filter(({ report }) => matchesLink(report.selection, link));
  const selectedInput = link?.report || (link?.ref && matchingInputs.length > 1) ? undefined : matchingInputs[0];
  const selected = stored?.snapshot.report ?? selectedInput?.report;
  const shownInputs = inputs.filter(({ report }) => match(report));
  const shownReports = reports.filter((entry) => {
    if (!isAvailableReport(entry)) return matchesSearch(query, entry.ref.asset_id, entry.ref.content_hash, corruptReportMessage);
    return match(entry.snapshot.report) || (!!query && matchesSearch(query, entry.ref.asset_id));
  });
  function target(report: Report, reportRef?: Schema['AssetVersionRef']) {
    const { selection } = report;
    return evaluationTarget(view, { ref: selection.target_ref, dataset: selection.dataset_ref,
      field: selection.field_key ?? undefined, report: reportRef, kind: selection.kind });
  }
  function row(report: Report, saved?: Schema['StoredEvaluation']) {
    const current = saved ? !!stored && refKey(saved.ref) === refKey(stored.ref) : report === selected && !stored;
    const status = saved?.snapshot.gate_status ?? report.status;
    return <EvaluationLink key={saved ? refKey(saved.ref) : reportKey(report)} target={target(report, saved?.ref)}
      className="evaluation-result-row" open={open} current={current}>
      <div className="validation-row"><strong>{reportLabel(report)}</strong><span className={'validation-tag ' + status}>{statusText[status]}</span></div>
      <p>{report.dataset.name} · {report.selection.target_ref.version} · {saved ? time.format(new Date(saved.snapshot.evaluated_at)) : '已登记证据'}</p>
      <p>P {percent(report.precision)} · R {percent(report.recall)} · U {percent(report.unknown_rate)}</p>
    </EvaluationLink>;
  }

  const unavailable = kind === 'subject' || kind === 'tool';
  return <div className="validation-columns evaluation-columns">
    <section className="panel validation-reports evaluation-results" aria-label="评测报告列表">
      <div className="evaluation-list-header">
        <nav className="evaluation-switch" aria-label="结果视图">
          <EvaluationLink target={evaluationTarget('rule')} open={open} current={view === 'rule'}>算法结果</EvaluationLink>
          <EvaluationLink target={evaluationTarget('question')} open={open} current={view === 'question'}>积木结果</EvaluationLink>
        </nav>
        {view === 'question' && <nav className="evaluation-blocks" aria-label="积木分类">
          {blockKinds.map((item) => <EvaluationLink key={item.kind} target={evaluationTarget('question', { kind: item.kind })}
            open={open} current={kind === item.kind}>{item.label}</EvaluationLink>)}
        </nav>}
        <ListSearch label="搜索评测报告" value={query} onChange={setQuery} />
      </div>
      {!unavailable && <>
        {shownReports.length > 0 && <h2>不可变报告（{shownReports.length}）</h2>}
        {shownReports.map((saved) => isAvailableReport(saved)
          ? row(saved.snapshot.report, saved)
          : <div key={refKey(saved.ref)} className="evaluation-result-row">
            <span className="validation-tag failed">{corruptReportMessage}</span>
            <p><code className="validation-digest">{saved.ref.asset_id}@{saved.ref.version} · {saved.ref.content_hash}</code></p>
          </div>)}
        {shownInputs.length > 0 && <h2>已登记评测证据（{shownInputs.length}）</h2>}
        {shownInputs.map(({ report }) => row(report))}
        {!loading && !shownInputs.length && !shownReports.length &&
          <p className="validation-pad" role="status">{query ? '没有符合条件的评测报告。' : '暂无已登记评测证据。'}</p>}
      </>}
    </section>
    <div className="validation-stack">
      {unavailable ? <section className="panel validation-pad"><h2>暂无{kind === 'subject' ? '主体' : '工具'}评测结果</h2>
        <p className="validation-muted">{unsupported[kind]}</p></section> : <>
        {loading && <p className="panel validation-pad" role="status">正在读取评测报告…</p>}
        {errors.map((error, index) => <p key={index} role="alert" className="validation-error">{error}</p>)}
        {selected && <ReportDetail report={selected} stored={stored} open={open}
          evidenceSource={stored?.snapshot.evidence_source ?? selectedInput?.evidence_source ?? '—'} />}
        {!loading && !selected && <section className="panel validation-pad">
          <h2>{link?.ref || link?.report ? '所选精确版本暂无可读报告' : reports.length ? '选择一份报告' : '暂无评测报告'}</h2>
          <p className="validation-muted">已登记的标签与观测可在发起评测页重算。已保存报告可按精确引用查询。</p>
        </section>}
      </>}
    </div>
  </div>;
}

const pageLabels: Record<EvaluationPage, string> = {
  rule: '算法评测结果', question: '积木能力评测结果', launch: '发起评测', datasets: '测试数据管理',
};

export function Evaluation({ onCrumbs, link, open, searches, setSearch }: {
  onCrumbs: (crumbs: Crumb[]) => void; link?: EvalLink; open: OpenLink;
  searches: Partial<Record<EvaluationPage, string>>; setSearch: (view: EvaluationPage, value: string) => void;
}) {
  const view = link?.view ?? 'rule';
  useEffect(() => {
    onCrumbs([{ label: pageLabels[view] }]);
  }, [view, onCrumbs]);
  const query = searches[view] ?? '';
  const changeQuery = (value: string) => setSearch(view, value);
  return <div className="center validation-stack">
    <nav className="panel evaluation-menu" aria-label="评测中心页面">
      <EvaluationLink target={evaluationTarget('rule')} open={open} current={view === 'rule' || view === 'question'}>离线评测结果</EvaluationLink>
      <EvaluationLink target={evaluationTarget('launch')} open={open} current={view === 'launch'}>发起评测</EvaluationLink>
      <EvaluationLink target={evaluationTarget('datasets')} open={open} current={view === 'datasets'}>测试数据管理</EvaluationLink>
    </nav>
    {view === 'launch' ? <EvaluationLaunch open={open} link={link} />
      : view === 'datasets' ? <EvaluationDatasets open={open} link={link} query={query} setQuery={changeQuery} />
        : <Results view={view} link={link} open={open} query={query} setQuery={changeQuery} />}
  </div>;
}
