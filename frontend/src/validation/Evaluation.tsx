import { useEffect, useId, useRef, useState } from 'react';
import { Play, X } from 'lucide-react';
import { evaluations } from '../api/workbench';
import type { Schema } from '../api/workbench';
import type { Crumb } from '../TopBar';
import type { WorkbenchLink } from '../inspection/common';
import { AssetVersionRefChip, ListSearch, matchesSearch, SegmentedControl } from '../components';
import { refKey } from '../algorithm/ast';
import { percent } from '../GateResult';
import './validation.css';

type Report = Schema['EvaluationReport'];
type Kind = Report['selection']['kind'];
type Filter = 'ALL' | Schema['CaseDetail']['kind'];
const views = [{ value: 'rule', label: '算法评测' }, { value: 'question', label: '积木能力评测' }] as const;
const filters = [{ value: 'ALL', label: '全部' }, ...(['FP', 'FN', 'UNKNOWN'] as const).map((value) => ({ value, label: value }))] as const;
const labels = { true: '是', false: '否', unknown: '未知' } as const;
const statusText = { passed: '达标', failed: '未达标', missing: '缺少证据' } as const;
const time = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'medium' });

function reportKey({ selection: { target_ref, dataset_ref, field_key } }: Report) {
  return JSON.stringify([refKey(target_ref), refKey(dataset_ref), field_key ?? null]);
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

function ReportDetail({ report, execution }: { report: Report; execution?: string }) {
  const { selection, dataset } = report;
  return (
    <div className="validation-stack">
      <section className="panel validation-pad" aria-label="离线评测报告">
        <div className="validation-row validation-divider">
          <div className="validation-inline">
            <h2>{report.target_name}</h2>
            <AssetVersionRefChip value={selection.target_ref} kind={selection.kind} />
            {selection.field_key && <code className="validation-code">{selection.field_key}</code>}
          </div>
          <span className={'validation-tag ' + report.status}>{statusText[report.status]}</span>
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
          {execution && <p role="status" className="validation-complete">离线评测已完成 · {time.format(new Date(execution))}</p>}
        </div>
        <Metrics report={report} />
      </section>
      <Cases key={reportKey(report)} report={report} />
    </div>
  );
}

export function Evaluation({ onCrumbs, link }: { onCrumbs: (crumbs: Crumb[]) => void; link?: Extract<WorkbenchLink, { page: '评测中心' }> }) {
  const [query, setQuery] = useState('');
  const [kind, setKind] = useState<Kind>('rule');
  const [reports, setReports] = useState<Report[]>([]);
  const [selected, setSelected] = useState('');
  const [target, setTarget] = useState(link?.ref);
  const [requested, setRequested] = useState('');
  const [execution, setExecution] = useState<Schema['EvaluationExecution']>();
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');
  const [runError, setRunError] = useState('');
  const [modal, setModal] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const report = reports.find((row) => reportKey(row) === selected) ?? (target
    ? reports.find((row) => refKey(row.selection.target_ref) === refKey(target)
      && (!link?.dataset || refKey(row.selection.dataset_ref) === refKey(link.dataset)))
    : reports[0]);
  const shownReports = reports.filter((row) => matchesSearch(query, reportLabel(row), row.dataset.name,
    row.selection.target_ref.asset_id, row.selection.dataset_ref.asset_id));
  const input = reports.find((row) => reportKey(row) === requested);

  useEffect(() => {
    let active = true;
    onCrumbs([{ label: kind === 'rule' ? '算法评测报告' : '积木能力评测' },
      ...(link?.ref ? [{ label: `${link.ref.asset_id}@${link.ref.version}` }] : [])]);
    void evaluations.list(kind).then((rows) => { if (active) setReports(rows); })
      .catch((err: unknown) => { if (active) setError(String(err)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [kind, link, onCrumbs]);

  function switchView(next: Kind) {
    if (next === kind) return;
    setKind(next);
    setQuery('');
    setReports([]);
    setSelected('');
    setTarget(undefined);
    setExecution(undefined);
    setError('');
    setLoading(true);
  }

  async function run() {
    if (!input || running) return;
    setRunning(true);
    setRunError('');
    try {
      const result = await evaluations.run(input.selection);
      setReports((rows) => rows.map((row) => reportKey(row) === requested ? result.report : row));
      setSelected(requested);
      setExecution(result);
      dialog.current?.close();
    } catch (err) {
      setRunError(String(err));
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="center validation-stack">
      <header className="panel center-heading">
        <div className="validation-inline">
          <SegmentedControl label="评测视图" options={views} value={kind} select={switchView} />
          <button className={modal ? 'soft-btn' : 'primary-btn'} disabled={!reports.length} onClick={() => {
            setRequested(report ? reportKey(report) : '');
            setRunError('');
            setModal(true);
            dialog.current?.showModal();
          }}><Play />发起新评测</button>
        </div>
      </header>
      {loading && <p role="status">正在读取离线报告…</p>}
      {error && <p role="alert" className="validation-error">{error}</p>}
      {!loading && !error && !report && (
        <section className="panel validation-pad">
          <h2>{target ? '所选精确版本暂无评测报告' : `暂无${kind === 'rule' ? '算法' : '积木能力'}评测报告`}</h2>
          {target && <AssetVersionRefChip value={target} kind="rule" />}
          <p className="validation-muted">安装方登记带真值及观测结果的离线材料后，可在这里核对并重新评测。</p>
          {target && reports.length > 0 && <button className="soft-btn" onClick={() => setTarget(undefined)}>查看其他规则的报告</button>}
        </section>
      )}
      {report && (
        <div className="validation-columns">
          <section className="panel validation-reports" aria-label="评测报告列表">
            <h2>评测报告（{shownReports.length}）</h2>
            <div className="list-search-row"><ListSearch label="搜索评测报告" value={query} onChange={setQuery} /></div>
            {!shownReports.length && <p className="validation-pad" role="status">没有符合条件的评测报告。</p>}
            {shownReports.map((row) => (
              <button type="button" key={reportKey(row)} aria-pressed={row === report} onClick={() => setSelected(reportKey(row))}>
                <div className="validation-row">
                  <strong>{reportLabel(row)}</strong>
                  <span className={'validation-tag ' + row.status}>{statusText[row.status]}</span>
                </div>
                <p>{row.dataset.name} · v{row.selection.target_ref.version}</p>
                <p className="tabular-nums">P {percent(row.precision)} · R {percent(row.recall)} · U {percent(row.unknown_rate)}</p>
              </button>
            ))}
          </section>
          <ReportDetail report={report} execution={execution && reportKey(execution.report) === reportKey(report) ? execution.evaluated_at : undefined} />
        </div>
      )}
      <dialog className="ref-dialog validation-dialog" ref={dialog} aria-labelledby={title}
        onClose={() => setModal(false)} onCancel={(event) => { if (running) event.preventDefault(); }}>
        <div className="dialog-head">
          <Play size={18} /><h2 id={title}>发起新评测</h2>
          <button type="button" className="validation-close" aria-label="关闭评测窗口" disabled={running} onClick={() => dialog.current?.close()}><X size={18} /></button>
        </div>
        <form className="validation-form" onSubmit={(event) => { event.preventDefault(); void run(); }}>
          <label>数据集与受评版本
            <select autoFocus value={requested} disabled={running} onChange={(event) => setRequested(event.target.value)}>
              {reports.map((row) => <option key={reportKey(row)} value={reportKey(row)}>{row.dataset.name} · {reportLabel(row)}@{row.selection.target_ref.version}</option>)}
            </select>
          </label>
          {input && <p className="validation-muted">{input.dataset.scope} · {input.sample_count} 个样本</p>}
          {runError && <p role="alert" className="validation-error">{runError}</p>}
          <div className="validation-inline">
            <button type="submit" className="primary-btn" disabled={!input || running}>{running ? '正在评测…' : '提交离线评测'}</button>
            <button type="button" className="soft-btn" disabled={running} onClick={() => dialog.current?.close()}>取消</button>
          </div>
        </form>
      </dialog>
    </div>
  );
}
