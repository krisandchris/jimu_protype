import { useState } from 'react';
import { FlaskConical } from 'lucide-react';
import { ruleDrafts, workbench } from '../api/workbench';
import type { Schema } from '../api/workbench';
import type { ConditionField } from './ast';

type Row = Schema['TrialRow'];
type Truth = NonNullable<Row['inputs'][string]>;
type Case = { inputs: Row['inputs']; expected: Truth; result?: Row };
const values: Truth[] = ['true', 'false', 'unknown'];
const rootTruth = (row: Row) => row.result.trace.nodes.at(-1)?.truth?.value;

function Trace({ row }: { row: Row }) {
  return <details className="trial-trace">
    <summary>求值轨迹</summary>
    <div className="trace-content" tabIndex={0} aria-label="后端求值轨迹">
      <p><code>{row.result.judgment.rule_trace_ref}</code></p>
      <ol>{row.result.trace.nodes.map((step) => <li key={step.node_id}>
        <code>{step.source_ast_path}</code><span>{step.truth?.value ?? step.state}</span>
      </li>)}</ol>
    </div>
  </details>;
}

export function ObservationSandbox({ draft, ready, fields }: {
  draft: Schema['RuleDraftInput']; ready: boolean; fields: ConditionField[];
}) {
  const [entries, setEntries] = useState<Record<string, string>>({});
  const [outcome, setOutcome] = useState<{ draft: typeof draft; result: Schema['RuleEvaluationResult'] }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const result = outcome?.draft === draft ? outcome.result : undefined;
  async function run() {
    if (busy || !ready) return;
    setBusy(true);
    setError('');
    setOutcome(undefined);
    try {
      const answers = fields.flatMap(({ node, key, enumValues }) => {
        const ref = node.declaration.fact_ref;
        if (ref.source !== 'observation') return [];
        const selected = entries[key];
        const value = selected === undefined || selected === '' ? null : enumValues ? selected : selected === 'true';
        return [{ question_ref: ref.question_ref, field_key: ref.field_key, value }];
      });
      const result = await ruleDrafts.trial({ draft, sample: {
        image_execution_id: 'workbench-trial', target_instance_id: 'workbench-target', answers,
      } });
      setOutcome({ draft, result });
    } catch (reason) { setError(String(reason)); }
    finally { setBusy(false); }
  }
  const status = result?.judgment.status;
  const truth = result?.trace.nodes.at(-1)?.truth?.value;
  return <aside className="panel sandbox">
    <h2 className="sandbox-title"><FlaskConical size={16} aria-hidden="true" /> 同一目标三值试算</h2>
    <form className="sandbox-body" onSubmit={(event) => { event.preventDefault(); void run(); }}>
      <p>输入同一目标的假定观察值，由后端运行规则。</p>
      <fieldset className="fact-inputs" disabled={busy}>
        <legend className="sr-only">同一目标的观察值</legend>
        {fields.map(({ key, name, enumValues }) => <label key={key}>{name}
          <select name={name} value={entries[key] ?? ''} onChange={(event) => {
            setEntries({ ...entries, [key]: event.target.value }); setOutcome(undefined);
          }}>
            <option value="">证据不足 (unknown)</option>
            {(enumValues ?? ['true', 'false']).map((value) => <option key={value}>{value}</option>)}
          </select>
        </label>)}
      </fieldset>
      <button className="action" disabled={!ready || busy}>试算此组事实</button>
      {result && <><output className="trial-result" data-truth={truth}>
        <strong>{truth === 'true' ? '告警' : truth === 'false' ? '已排除' : truth === 'unknown' ? '证据不足' : '求值失败'}</strong>
        <code>{status}</code></output><Trace row={{ inputs: {}, result }} /></>}
      {error && <p role="alert">{error}</p>}
    </form>
  </aside>;
}

export function Sandbox({ draft, ready, columns }: {
  draft: Schema['RuleDraftInput']; ready: boolean; columns: string[];
}) {
  const [entries, setEntries] = useState<Row['inputs']>({});
  const [result, setResult] = useState<{ draft: typeof draft; value: Row }>();
  const [table, setTable] = useState<{ draft: typeof draft; value: Row[] }>();
  const [cases, setCases] = useState<Case[]>([]);
  const [runDraft, setRunDraft] = useState<typeof draft>();
  const [expected, setExpected] = useState<Truth>('unknown');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const inputs = Object.fromEntries(columns.map((column) => [column, entries[column] ?? 'true']));
  const single = result?.draft === draft ? result.value : undefined;
  const rows = table?.draft === draft ? table.value : undefined;

  async function run(task: () => Promise<void>) {
    setBusy(true);
    setError('');
    try { await task(); } catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  }

  async function trial(inputs: Row['inputs']) {
    const [row] = await workbench.trials({ draft, inputs });
    return row;
  }

  return <aside className="panel sandbox">
    <h2 className="sandbox-title"><FlaskConical size={16} aria-hidden="true" /> K3 三值试算沙箱</h2>
      <div className="sandbox-body">
        <div className="fact-inputs">{columns.map((column) =>
          <label key={column}><code>{column.split(':').at(-1)}</code>
            <select aria-label={column.split(':').at(-1)} value={inputs[column]} disabled={busy}
              onChange={(e) => { setEntries({ ...inputs, [column]: e.target.value as Truth }); setResult(undefined); }}>
              {values.map((value) => <option key={value}>{value}</option>)}
            </select>
          </label>)}</div>
        <div className="algorithm-actions">
          <button className="action" disabled={!ready || busy}
            onClick={() => void run(async () => setResult({ draft, value: await trial(inputs) }))}>试算此组事实</button>
          <button className="action" disabled={!ready || busy}
            onClick={() => void run(async () => setTable({ draft, value: await workbench.trials({ draft }) }))}>生成完整真值表</button>
        </div>
        {single && <>
          <output className="trial-result" data-truth={rootTruth(single)}>
            <strong>{rootTruth(single) ?? '求值失败'}</strong><code>{single.result.judgment.status}</code>
          </output>
          <Trace row={single} />
        </>}
        {rows && <details>
          <summary>完整真值表（{rows.length} 组）</summary>
          <div className="trial-table"><table>
            <thead><tr>{columns.map((column) => <th key={column}>{column.split(':').at(-1)}</th>)}<th>结果</th></tr></thead>
            <tbody>{rows.map((row, i) => <tr key={i}>
              {columns.map((column) => <td key={column}>{row.inputs[column]}</td>)}
              <td>{rootTruth(row)}</td>
            </tr>)}</tbody>
          </table></div>
        </details>}
        <section className="regression">
          <h3>回归用例 <small>仅当前编辑会话</small></h3>
          <div className="algorithm-actions">
            <label>期望值 <select value={expected} onChange={(e) => setExpected(e.target.value as Truth)}>
              {values.map((value) => <option key={value}>{value}</option>)}
            </select></label>
            <button className="action" disabled={!ready || busy}
              onClick={() => setCases([...cases, { inputs, expected }])}>挂载当前输入</button>
            <button className="action" disabled={!cases.length || !ready || busy} onClick={() => void run(async () => {
              const next: Case[] = [];
              const failures: string[] = [];
              for (const [i, test] of cases.entries()) {
                try { next.push({ ...test, result: await trial(test.inputs) }); }
                catch (e) { next.push({ ...test, result: undefined }); failures.push(`用例 ${i + 1} · ${String(e)}`); }
              }
              setCases(next);
              setRunDraft(draft);
              setError(failures.join('\n'));
            })}>运行全部用例</button>
          </div>
          {cases.map((test, i) => <div className="regression-case" key={i}>
            <strong>用例 {i + 1}</strong>
            <button className="action" disabled={busy} onClick={() => setCases(cases.filter((_, index) => index !== i))}>移除</button>
            <p>{Object.entries(test.inputs).map(([column, value]) => column.split(':').at(-1) + '=' + value).join(' · ')}</p>
            <p>期望 <code>{test.expected}</code> · 实测 <code>{runDraft === draft && test.result ? rootTruth(test.result) : '待运行'}</code>
              {runDraft === draft && test.result && (rootTruth(test.result) === test.expected ? ' · 通过' : ' · 未通过')}</p>
            {runDraft === draft && test.result && <Trace row={test.result} />}
          </div>)}
        </section>
        {error && <p role="alert" className="algorithm-error">{error}</p>}
      </div>
  </aside>;
}
