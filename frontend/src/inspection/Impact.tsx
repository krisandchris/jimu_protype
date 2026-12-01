import { useEffect, useState } from 'react';
import { ArrowLeftRight, ArrowRight, Search } from 'lucide-react';
import { inspection } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { refKey } from '../algorithm/ast';
import { AssetVersionRefChip } from '../components';
import { EvaluationLink } from '../validation/evaluationLinks';
import type { OpenLink } from '../validation/evaluationLinks';
import { Diagnostic, Table } from './common';
import type { ExactRef, WorkbenchLink } from './common';
import { DiffLines, QuestionDetails, RuleDetails, ScenarioDetails, SubjectDetails } from './ImpactDetails';

type Version = Schema['VersionItem'];
type Kind = Version['asset_type'];
const kinds = {
  question: '观察问题 · N04',
  subject: '观察主体 · N03',
  rule: '巡检算法 · Rule',
  scenario: '场景发布包 · Scenario',
} satisfies Record<Kind, string>;
const kindOrder = Object.keys(kinds) as Kind[];
const sideLabel = { before: '基准版', after: '目标版' } as const;

function exactLink(kind: Kind, ref: ExactRef): WorkbenchLink {
  if (kind === 'rule') return { page: '算法工作台', ref };
  if (kind === 'scenario') return { page: '场景与发布', ref };
  return { page: '能力中心', ref };
}

function pointKey(point: Pick<Schema['PointRecord'], 'deployment_digest' | 'project' | 'point'>) {
  return JSON.stringify([point.deployment_digest, point.project, point.point]);
}

function ScopeDetails({ data, open }: { data: Schema['InspectionDiff']; open: OpenLink }) {
  const connected = data.registry_status === 'available' && data.settings_status === 'available';
  const feedback = data.coverage?.feedback;
  const matched = new Map((feedback?.points ?? []).map((point) => [pointKey(point), point]));

  function coverageLabel(point: Schema['PointRecord']) {
    if (data.coverage?.error) return '回流索引不可用';
    if (!feedback?.source) return '现场回流未接入';
    const row = matched.get(pointKey(point));
    if (!row) return '点位未核验';
    const source = feedback.origin === 'controlled' ? '受控索引' : '现场索引';
    const state = !row.covered ? '七日覆盖不足' : row.status === 'zero' ? '七日完整覆盖 · 0 条执行' : '七日完整覆盖';
    return [source, state, row.unverifiable_ids.length ? `${row.unverifiable_ids.length} 条归档不可核验` : '', row.records.length ? `${row.records.length} 条已核验归档` : ''].filter(Boolean).join(' · ');
  }

  function pointCount(side: Schema['ImpactPoint']['revision']) {
    return new Set(data.points.filter((row) => row.revision === side)
      .map(({ point }) => JSON.stringify([point.project, point.point]))).size;
  }

  const sourceText = data.coverage?.error ? `索引不可用 · ${data.coverage.error}`
    : !feedback?.source ? '现场回流未接入'
    : feedback.origin === 'controlled' ? '现场回流未接入 · 已核对受控索引' : '已接入现场索引';

  return <>
    <div className="inspection-kpis inspection-impact-kpis">
      <div className="panel"><p>基准 → 目标切换校验</p>
        <strong className={data.diff.switch_blocked ? 'inspection-red' : ''}>{data.diff.switch_blocked
          ? '发现断链' : data.diff.downstream.references.length ? '无断链诊断' : '无基准侧下游引用'}</strong>
        <small>{data.diff.broken_paths.length} 条诊断</small>
      </div>
      <div className="panel"><p>两侧已登记点位</p><strong className="inspection-blue">{connected ? `${pointCount('before')} → ${pointCount('after')}` : '—'}</strong>
        <small>基准 → 目标，分别按项目与点位去重</small></div>
      <div className="panel"><p>近七日执行覆盖</p><strong className="impact-coverage-label">{sourceText}</strong>
        <small>实际告警投递未接入</small></div>
    </div>
    <section className="panel">
      <h2 className="inspection-table-heading">基准版本关联规则与引用路径</h2>
      <Table name="基准版本关联规则与引用路径" headings={['精确规则版本', '字段', '引用路径', '切换诊断', '操作']}>
        {data.rule_paths.map((use, index) => <tr key={index}>
          <th scope="row"><AssetVersionRefChip value={use.source_ref} kind="rule" /></th>
          <td><code>{use.field_key ?? '—'}</code></td><td><code>{use.path}</code></td>
          <td>{data.diff.broken_paths.filter((p) => p.path === use.path && refKey(p.rule_ref) === refKey(use.source_ref)
            && p.field_key === use.field_key).map((p) => p.reason).join('；') || '—'}</td>
          <td className="inspection-row-actions"><EvaluationLink open={open} target={exactLink('rule', use.source_ref)}>查看规则 <ArrowRight size={13} /></EvaluationLink></td>
        </tr>)}
        {!data.rule_paths.length && <tr><td colSpan={5}>基准版本暂无关联规则路径。</td></tr>}
      </Table>
    </section>
    <section className="panel">
      <h2 className="inspection-table-heading">部署登记点位与执行覆盖</h2>
      {feedback?.source && <p className="impact-window">{feedback.origin === 'controlled' ? '受控工程数据' : '现场索引'} · {feedback.source} · [{feedback.start}, {feedback.end}) UTC</p>}
      <Table name="部署登记点位与执行覆盖" headings={['版本侧', '场景快照', '项目 / 点位', '告警级别', '执行覆盖', '操作']}>
        {data.points.map(({ point, release_ref, bundle_digest, revision }) => <tr key={JSON.stringify([revision, refKey(release_ref), bundle_digest, pointKey(point)])}>
          <td>{sideLabel[revision]}</td><td><AssetVersionRefChip value={release_ref} kind="scenario" /></td>
          <th scope="row">{point.project} / {point.point}</th><td>{point.alert_level}</td><td>{coverageLabel(point)}</td>
          <td className="inspection-row-actions"><EvaluationLink open={open} target={{ page: '部署与策略', point, ref: release_ref, bundle: bundle_digest }}>查看策略 <ArrowRight size={13} /></EvaluationLink></td>
        </tr>)}
        {!data.points.length && <tr><td colSpan={6}>{connected ? '两侧暂无已登记点位。' : '部署登记或点位配置来源未接入。'}</td></tr>}
      </Table>
      {connected && data.points.length > 0 && (!pointCount('before') || !pointCount('after')) &&
        <p className="impact-window">{pointCount('before') ? '目标版' : '基准版'}暂无已登记点位。</p>}
    </section>
  </>;
}

export function Impact({ active = true, open, onContext }: { active?: boolean; open: OpenLink; onContext: (context: { mode: string; title?: string; reset: () => void }) => void }) {
  const [catalog, setCatalog] = useState<Version[]>();
  const [kind, setKind] = useState<Kind>('question');
  const [id, setId] = useState('');
  const [beforeKey, setBefore] = useState('');
  const [afterKey, setAfter] = useState('');
  const [assetSearch, setAssetSearch] = useState('');
  const [versionSearch, setVersionSearch] = useState('');
  const [error, setError] = useState('');
  const [result, setResult] = useState<{ query: string; data?: Schema['InspectionDiff']; error?: string }>();
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    setError('');
    void inspection.versions(controller.signal).then((rows) => {
      if (controller.signal.aborted) return;
      const known = new Set(rows.map((row) => refKey(row.ref)));
      setBefore((value) => known.has(value) ? value : '');
      setAfter((value) => known.has(value) ? value : '');
      setCatalog((previous) => {
        const refs = new Map(previous?.map((row) => [refKey(row.ref), row.ref]));
        return rows.map((row) => ({ ...row, ref: refs.get(refKey(row.ref)) ?? row.ref }));
      });
    }).catch((err: unknown) => { if (!controller.signal.aborted) setError(String(err)); });
    return () => controller.abort();
  }, [active]);
  const options = catalog?.filter((row) => row.asset_type === kind) ?? [];
  const needle = assetSearch.trim().toLowerCase();
  const matchesAsset = (row: Version) => `${row.name} ${row.ref.asset_id}`.toLowerCase().includes(needle);
  const ids = new Map(options.filter((row) => row.ref.asset_id === id || matchesAsset(row))
    .map((row) => [row.ref.asset_id, row.name]));
  const versions = options.filter((row) => row.ref.asset_id === id);
  const versionNeedle = versionSearch.trim().toLowerCase();
  const matchesVersion = (row: Version) => `v${row.ref.version} ${row.ref.content_hash}`.toLowerCase().includes(versionNeedle);
  const visibleVersions = versions.filter((row) => [beforeKey, afterKey].includes(refKey(row.ref)) || matchesVersion(row));
  const before = versions.find((row) => refKey(row.ref) === beforeKey)?.ref;
  const after = versions.find((row) => refKey(row.ref) === afterKey)?.ref;
  const query = JSON.stringify([kind, beforeKey, afterKey]);
  const current = result?.query === query ? result : undefined;

  function clearVersions() { setBefore(''); setAfter(''); setResult(undefined); setVersionSearch(''); }
  function clear() { setId(''); setAssetSearch(''); clearVersions(); }
  function changeKind(next: Kind) { if (kind !== next) { clear(); setKind(next); } }

  useEffect(() => {
    const title = before && after ? `${before.asset_id} · ${before.version} → ${after.version}` : undefined;
    onContext({ mode: kinds[kind], title, reset: clear });
  }, [kind, before, after, onContext]);

  useEffect(() => {
    if (!before || !after || before.version === after.version) return;
    const controller = new AbortController();
    void inspection.impact({ asset_type: kind, before, after }, controller.signal).then((data) => {
      if (controller.signal.aborted) return;
      if (data.asset_type !== kind || refKey(data.diff.before) !== beforeKey || refKey(data.diff.after) !== afterKey) {
        throw new Error('差异回执与选择的种类或精确版本不一致。');
      }
      setResult({ query, data });
    }).catch((err: unknown) => { if (!controller.signal.aborted) setResult({ query, error: String(err) }); });
    return () => controller.abort();
  }, [kind, query, before, after, beforeKey, afterKey]);

  const data = current?.data;
  function versionSelect(label: string, value: string, other: string, select: (key: string) => void) {
    return <label>{label}
      <select value={value} disabled={!versions.length} onChange={(event) => { setResult(undefined); select(event.target.value); }}>
        <option value="">选择{label}</option>
        {visibleVersions.map((row) => <option value={refKey(row.ref)} key={refKey(row.ref)} disabled={refKey(row.ref) === other}>
          {row.ref.version} · {row.ref.content_hash.slice(-10)}
        </option>)}
      </select>
    </label>;
  }
  return <div className="inspection">
    <section className="panel impact-controls">
      <div className="impact-tabs" role="group" aria-label="比较资产类型">
        {kindOrder.map((value) => <button key={value} type="button" aria-pressed={kind === value} onClick={() => changeKind(value)}>{kinds[value]}</button>)}
      </div>
      <search className="impact-compare" aria-label="精确版本比较选项">
        <label>搜索对象 <span className="impact-search"><Search size={14} aria-hidden="true" />
          <input type="search" value={assetSearch} placeholder="名称或 ID" onChange={(event) => setAssetSearch(event.target.value)} />
        </span></label>
        <label>对比对象 <select value={id} disabled={!ids.size} onChange={(event) => { clearVersions(); setId(event.target.value); }}>
          <option value="">请选择对象</option>
          {[...ids].map(([key, name]) => <option key={key} value={key}>{name === key ? key : `${name} · ${key}`}</option>)}
        </select></label>
        <label>搜索版本 <input type="search" disabled={!id} value={versionSearch} placeholder="版本或摘要"
          onChange={(event) => setVersionSearch(event.target.value)} /></label>
        {versionSelect('基准版本', beforeKey, afterKey, setBefore)}
        {versionSelect('目标版本', afterKey, beforeKey, setAfter)}
        <button type="button" className="soft-btn" disabled={!before || !after} onClick={() => {
          setResult(undefined); setBefore(afterKey); setAfter(beforeKey);
        }}><ArrowLeftRight size={15} />互换</button>
        <button type="button" className="soft-btn" disabled={!id && !assetSearch && !versionSearch} onClick={clear}>清空</button>
      </search>
      {catalog && needle && !options.some(matchesAsset) && <p role="status">没有匹配的对象。</p>}
      {id && versionNeedle && !versions.some(matchesVersion) && <p role="status">没有匹配的版本。</p>}
    </section>
    {error && <p role="alert" className="validation-error">{error}</p>}
    {!error && !catalog && <p role="status">正在读取版本目录…</p>}
    {catalog && options.length === 0 && <p className="panel inspection-body">此类型暂无版本。</p>}
    {catalog && options.length > 0 && (!before || !after) && <p className="panel inspection-body">
      {id && versions.length < 2 ? '该对象目前只有一个精确版本。' : '选择同一资产的两个不同版本，查看声明、引用与运行影响。'}
    </p>}
    {before && after && !current && <p role="status">正在核对两份版本与引用…</p>}
    {current?.error && <p role="alert" className="validation-error">{current.error}</p>}
    {data && before && after && <div className="impact-result" key={query}>
      <section className="panel inspection-body impact-exact">
        {([['基准版', before], ['目标版', after]] as const).map(([label, ref]) => <div className="inspection-actions" key={label}>
          <strong>{label}</strong><AssetVersionRefChip value={ref} kind={kind} />
          <EvaluationLink open={open} target={exactLink(kind, ref)}>查看{label}详情 <ArrowRight size={13} /></EvaluationLink>
        </div>)}
      </section>
      {kind === 'question' && <QuestionDetails data={data} />}
      {data.subject_diff && <SubjectDetails data={data.subject_diff} />}
      {data.rule_diff && <RuleDetails data={data.rule_diff} before={before} after={after} open={open} />}
      {data.scenario_diff && <ScenarioDetails data={data.scenario_diff} before={before} after={after} open={open} />}
      <ScopeDetails data={data} open={open} />
      <section className="panel inspection-body">
        {!!data.diff.changes.length && <details><summary>查看声明字段差异</summary><DiffLines label="声明字段差异" lines={data.diff.changes} /></details>}
        <Diagnostic value={data} />
      </section>
    </div>}
  </div>;
}
