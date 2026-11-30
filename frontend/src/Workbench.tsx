import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { workbench } from './api/workbench';
import type { Schema } from './api/workbench';
import { GateResult } from './GateResult';
import mask from './examples/mask.json?raw';

export const sections = ['发布校验', '资产摘要', '规则试算'] as const;
export type Section = (typeof sections)[number];

function Editor({
  label,
  value,
  onChange,
  rows = 6,
}: {
  label: string;
  value: string;
  onChange: (s: string) => void;
  rows?: number;
}) {
  return (
    <label className="block space-y-2">
      <span className="text-sm font-semibold">{label}</span>
      <textarea
        spellCheck={false}
        rows={rows}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="block w-full rounded-md border border-slate-300 bg-slate-50 p-3 font-mono text-xs leading-5"
      />
    </label>
  );
}

function Json({ value, title }: { value: unknown; title: string }) {
  return (
    <details className="mt-2 text-sm">
      <summary>{title}</summary>
      <pre className="max-h-96 overflow-auto p-3 text-xs">{JSON.stringify(value, null, 2)}</pre>
    </details>
  );
}

function Panel({ children }: { children: ReactNode }) {
  return <section className="panel space-y-4 p-5">{children}</section>;
}

export function Workbench({ page }: { page: Section }) {
  const [source, setSource] = useState(mask);
  const [gate, setGate] = useState<Schema['ReleaseGate']>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => setError(''), [page]);
  const [asset, setAsset] = useState('');
  const [hash, setHash] = useState<Schema['AssetVersionRef']>();
  const [ruleIndex, setRuleIndex] = useState(0);
  const [table, setTable] = useState<Schema['TrialRow'][]>();
  const [inputs, setInputs] = useState<Schema['TrialRow']['inputs']>({});
  const [single, setSingle] = useState<Schema['RuleEvaluationResult']>();
  const [finalFacts, setFinalFacts] = useState('');
  const snapshot = gate?.structural.snapshot;
  const rules =
    snapshot?.release.categories.filter((c) =>
      snapshot.release.active_category_ids.includes(c.category_id),
    ) ?? [];
  const rule = rules[ruleIndex]?.rule_ref;

  function clearTrial() {
    setFinalFacts('');
    setTable(undefined);
    setSingle(undefined);
    setInputs({});
  }
  function editSource(s: string) {
    setSource(s);
    setGate(undefined);
    setRuleIndex(0);
    clearTrial();
    setAsset('');
    setHash(undefined);
    setError('');
  }
  async function run(fn: () => Promise<void>) {
    setError('');
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }
  function button(text: string, fn: () => Promise<void>, disabled = false) {
    return (
      <button
        type="button"
        className="action"
        disabled={busy || disabled}
        onClick={() => void run(fn)}
      >
        {text}
      </button>
    );
  }
  const check = button('校验快照', async () => {
    setGate(await workbench.gate(source));
  });
  return (
        <div className="mx-auto max-w-5xl space-y-5 p-5 lg:p-8">
          <h1 className="text-2xl font-bold">{page}</h1>
          <fieldset disabled={busy} className="min-w-0 space-y-5">
            <Panel>
              <details open={page === '发布校验' || !gate}>
                <summary className="font-semibold">当前场景快照</summary>
                <div className="my-3">
                  <Editor label="声明快照 JSON" value={source} onChange={editSource} rows={8} />
                </div>
                <button className="action mr-2" onClick={() => editSource(mask)}>
                  载入口罩示例
                </button>
                {check}
              </details>
            </Panel>
            {page === '发布校验' &&
              (gate ? (
                <GateResult gate={gate} />
              ) : (
                <p className="text-sm">提交快照可查看引用问题与逐规则评测证据。</p>
              ))}
            {page === '资产摘要' && (
              <Panel>
                {snapshot && (
                  <label className="block text-sm">
                    从当前快照载入
                    <select
                      className="action ml-2"
                      defaultValue=""
                      onChange={(e) => {
                        const items = [snapshot.release, ...snapshot.assets];
                        const item = items[Number(e.target.value)];
                        setAsset(JSON.stringify(item, null, 2));
                        setHash(undefined);
                      }}
                    >
                      <option disabled value="">
                        选择资产
                      </option>
                      {[snapshot.release, ...snapshot.assets].map((a, i) => (
                        <option value={i} key={i}>
                          {a.asset_type} ·{' '}
                          {'name' in a
                            ? a.name
                            : a.asset_type === 'scenario'
                              ? a.scenario_id
                              : a.content_hash.slice(-10)}{' '}
                          @ {a.version}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                <Editor
                  label="资产声明 JSON"
                  value={asset}
                  onChange={(s) => {
                    setAsset(s);
                    setHash(undefined);
                  }}
                />
                {button('计算规范摘要', async () => setHash(await workbench.hash(asset)))}
                {hash && (
                  <p className="break-all font-mono text-sm">
                    {hash.asset_id}@{hash.version} · {hash.content_hash}
                  </p>
                )}
              </Panel>
            )}
            {page === '规则试算' && (
              <Panel>
                <label className="block text-sm">
                  当前启用规则{' '}
                  <select
                    className="action"
                    value={ruleIndex}
                    onChange={(e) => {
                      setRuleIndex(Number(e.target.value));
                      clearTrial();
                    }}
                  >
                    {rules.map((c, i) => (
                      <option key={c.category_id} value={i}>
                        {c.category_id} · {c.rule_ref.version}
                      </option>
                    ))}
                  </select>
                </label>
                {button(
                  '生成完整真值表',
                  async () => {
                    if (!rule) return;
                    const rows = await workbench.trials({ snapshot_json: source, rule_ref: rule });
                    setTable(rows);
                    setInputs(rows[0]?.inputs ?? {});
                    setSingle(undefined);
                  },
                  !rule,
                )}
                {!rule && <p>请先校验含启用规则的快照。</p>}
                {table && (
                  <>
                    <div className="overflow-auto">
                      <table className="w-full text-left text-sm">
                        <caption className="sr-only">运行时三值求值结果</caption>
                        <thead>
                          <tr>
                            {Object.keys(inputs).map((k) => (
                              <th key={k}>{k}</th>
                            ))}
                            <th>规则判定</th>
                          </tr>
                        </thead>
                        <tbody>
                          {table.map((row, i) => (
                            <tr className="border-t" key={i}>
                              {Object.keys(inputs).map((k) => (
                                <td key={k}>{row.inputs[k]}</td>
                              ))}
                              <td>{row.result.judgment.status}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <div className="flex flex-wrap gap-3">
                      {Object.entries(inputs).map(([k, v]) => (
                        <label className="text-sm" key={k}>
                          {k}
                          <select
                            className="action"
                            value={v}
                            onChange={(e) => {
                              setInputs({ ...inputs, [k]: e.target.value as typeof v });
                              setSingle(undefined);
                                                      }}
                          >
                            {['true', 'false', 'unknown'].map((t) => (
                              <option key={t}>{t}</option>
                            ))}
                          </select>
                        </label>
                      ))}
                    </div>
                    {button('试算此组事实', async () => {
                      if (rule) {
                        const [row] = await workbench.trials({
                          snapshot_json: source,
                          rule_ref: rule,
                          inputs,
                        });
                        setSingle(row.result);
                      }
                    })}
                  </>
                )}
                <details>
                  <summary>使用完整最终事实试算（含工具）</summary>
                  <Editor
                    label="目标与最终事实 JSON（target、facts）"
                    value={finalFacts}
                    onChange={(s) => {
                      setFinalFacts(s);
                      setSingle(undefined);
                                      }}
                  />
                  {button('提交事实快照', async () => {
                    const input: Pick<Schema['FactTrial'], 'target' | 'facts'> =
                      JSON.parse(finalFacts);
                    setSingle(
                      await workbench.evaluate({
                        target: input.target,
                        facts: input.facts,
                        snapshot_json: source,
                      }),
                    );
                  })}
                </details>
                {single && (
                  <>
                    <p>{single.judgment.status}</p>
                    <Json title="查看事实、AST 路径与回执" value={single} />
                  </>
                )}
              </Panel>
            )}
          </fieldset>
          {busy && <p role="status">正在请求后端…</p>}
          {error && (
            <pre
              role="alert"
              className="max-h-80 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-red-50 p-4 text-xs text-red-800"
            >
              {error}
            </pre>
          )}
        </div>

  );
}
