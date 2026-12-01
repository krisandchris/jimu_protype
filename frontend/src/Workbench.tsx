import { useEffect, useId, useState } from 'react';
import type { ReactNode } from 'react';
import { workbench } from './api/workbench';
import type { Schema } from './api/workbench';
import { GateResult } from './GateResult';
import mask from './examples/mask.json?raw';

export const sections = ['发布校验', '工程快照校验', '规则试算'] as const;
export type Section = (typeof sections)[number];

function Editor({
  label,
  value,
  onChange,
  rows = 6,
  error,
}: {
  label: string;
  value: string;
  onChange: (s: string) => void;
  rows?: number;
  error?: { message: string; detail?: string };
}) {
  const errorId = useId();
  return (
    <div className="space-y-2">
      <label className="block space-y-2">
        <span className="text-sm font-semibold">{label}</span>
        <textarea
          spellCheck={false}
          rows={rows}
          value={value}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? errorId : undefined}
          onChange={(e) => onChange(e.target.value)}
          className="block w-full rounded-md border border-slate-300 bg-slate-50 p-3 font-mono text-xs leading-5"
        />
      </label>
      {error && <p className="problem" role="alert" id={errorId}>{error.message}</p>}
    </div>
  );
}

type SnapshotError = { message: string; detail?: string };

async function validateEngineeringInput<T>(
  input: string,
  label: string,
  submit: (input: string) => Promise<T>,
  setError: (error?: SnapshotError) => void,
): Promise<T | undefined> {
  if (!input.trim()) {
    setError({ message: `请输入${label} JSON。` });
    return;
  }
  setError();
  try {
    return await submit(input);
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    const message = /^HTTP 4\d\d\b/.test(detail)
      ? `${label}校验失败，请检查 JSON 格式与声明字段。`
      : `无法完成${label}校验，请检查工作台 API 连接后重试。`;
    setError({ message, detail });
  }
}

function Json({ value, title }: { value: unknown; title: string }) {
  return (
    <details className="mt-2 text-sm">
      <summary>{title}</summary>
      <pre className="max-h-96 overflow-auto p-3 text-xs">{typeof value === 'string' ? value : JSON.stringify(value, null, 2)}</pre>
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
  const [sourceError, setSourceError] = useState<SnapshotError>();
  const [assetError, setAssetError] = useState<SnapshotError>();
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
    setSourceError(undefined);
    setAssetError(undefined);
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
  const engineering = page === '工程快照校验';
  const structuralIssues = gate?.structural.snapshot === null ? gate.structural.issues : undefined;
  const snapshotError: SnapshotError | undefined = structuralIssues
    ? { message: '快照结构校验失败，请按问题路径检查 JSON 格式、声明字段和资产引用。' }
    : sourceError;
  const check = button('校验快照', async () => {
    if (engineering) {
      setGate(undefined);
      setGate(await validateEngineeringInput(source, '声明快照', workbench.gate, setSourceError));
    } else {
      setGate(await workbench.gate(source));
    }
  });
  return (
        <div className="space-y-4 p-4 lg:p-6">
          <fieldset disabled={busy} className="min-w-0 space-y-5">
            <Panel>
              <section>
                <h2 className="font-semibold">当前场景快照</h2>
                <div className="my-3">
                  <Editor label="声明快照 JSON" value={source} onChange={editSource} rows={8}
                    error={engineering ? snapshotError : undefined} />
                  {engineering && structuralIssues && (
                    <details className="mt-2 text-sm">
                      <summary>查看快照结构问题</summary>
                      <ul className="mt-2 space-y-3 break-all">
                        {structuralIssues.map(({ path, code, detail }, index) => (
                          <li key={index}>
                            <p>路径 <code>{path}</code> · 代码 <code>{code}</code></p>
                            <p className="whitespace-pre-wrap">详情 {detail}</p>
                          </li>
                        ))}
                      </ul>
                    </details>
                  )}
                  {engineering && snapshotError?.detail && <Json value={snapshotError.detail} title="查看快照校验排查信息" />}
                </div>
                <button className="action mr-2" onClick={() => editSource(mask)}>
                  载入口罩示例
                </button>
                {check}
              </section>
            </Panel>
            {page === '发布校验' &&
              (gate ? (
                <GateResult gate={gate} />
              ) : (
                <p className="text-sm">提交快照可查看引用问题与逐规则评测证据。</p>
              ))}
            {engineering && (
              <Panel>
                <h2 className="font-semibold">资产声明摘要</h2>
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
                        setAssetError(undefined);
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
                  error={assetError}
                  onChange={(s) => {
                    setAsset(s);
                    setHash(undefined);
                    setAssetError(undefined);
                  }}
                />
                {assetError?.detail && <Json value={assetError.detail} title="查看摘要计算排查信息" />}
                {button('计算规范摘要', async () => setHash(
                  await validateEngineeringInput(asset, '资产声明', workbench.hash, setAssetError),
                ))}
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
