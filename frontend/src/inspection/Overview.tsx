import { useEffect, useState } from 'react';
import { ChevronRight, Plus } from 'lucide-react';
import { inspection } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { refKey } from '../algorithm/ast';
import { Table } from './common';
import type { WorkbenchLink } from './common';
import './inspection.css';

type Version = Schema['OverviewVersion'];
type Scope = Schema['OverviewScope'];
type Open = (link: WorkbenchLink) => void;
type Filter = 'all' | 'online' | 'pending_evaluation';

const filters: Record<Filter, string> = {
  all: '全部', online: '已上线', pending_evaluation: '待达标',
};
const statuses: Record<Version['status'], string> = {
  online: '已上线', pending_deployment: '待部署', pending_evaluation: '待达标',
};
const sceneLabels: Record<string, string> = {
  synthetic_person_mask_visual: '人员口罩巡检',
  nonmotor_parking: '非机动车停车巡检',
};
const algorithmLabels: Record<string, string> = {
  人员可见未戴口罩: '未戴口罩',
  '地面停车白线完整可见，且车辆两个车轮接地点均位于线外。': '越线停放',
  '至少有一个车轮与地面的接触点位于黄色盲道上。': '车轮压盲道',
};

function businessName(value: string) {
  return value.replace(/[-_]n\d{2}[-_]task$/i, '') || value;
}

function sceneName(scene: Schema['OverviewRelease']) {
  const label = businessName(scene.name);
  return Object.hasOwn(sceneLabels, label) ? sceneLabels[label] : label;
}

function versionName(ref: Version['rule_ref']) {
  return businessName(ref.version).replace(/^v?(?=\d)/, 'v');
}

function algorithmName(name: string) {
  const label = businessName(name);
  return Object.hasOwn(algorithmLabels, label) ? algorithmLabels[label] : label;
}

function deploy(version: Version, open: Open, scope = version.scopes[0]) {
  const release = scope?.release ?? version.releases.find((item) => item.active);
  open({
    page: '部署与策略',
    rule: version.rule_ref,
    ref: release?.ref,
    bundle: scope?.bundle_digest,
    point: scope?.points[0],
  });
}

function detail(version: Version, open: Open) {
  open({ page: '算法工作台', ref: version.rule_ref });
}

function evaluationStatus(version: Version) {
  if (version.scopes.length) {
    return launchStatus(version.scopes[0]);
  }
  const gate = version.current_gate;
  if (gate.status === 'missing') return '缺少评测报告';
  if (gate.status === 'passed') return '当前评测已达标';
  const metric = (label: string, value?: number | null, limit?: number | null) =>
    value == null ? `${label}缺失` : limit != null && value < limit ? `${label}未达标` : '';
  return [metric('精确率', gate.precision, gate.minimum_precision),
    metric('召回率', gate.recall, gate.minimum_recall)].filter(Boolean).join(' · ');
}

function launchStatus(scope: Scope) {
  if (scope.launch_metrics?.status === 'passed') return '上线评测已达标';
  return scope.launch_status === 'unavailable' ? '上线评测回执不可读取' : '缺上线评测回执';
}

const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 });
function Metrics({ scope }: { scope?: Scope }) {
  const values = scope?.launch_metrics;
  const metrics = [
    ['Precision', values?.precision],
    ['Recall', values?.recall],
    ['Unknown', values?.unknown_rate],
  ] as const;
  return <div className="overview-metrics">
    {metrics.map(([name, value]) => <span key={name}>{name} <strong>{value == null ? '—' : percent.format(value)}</strong></span>)}
  </div>;
}

function History({ versions, open }: { versions: Version[]; open: Open }) {
  return <ul className="overview-history">
    {versions.map((version) => <li key={refKey(version.rule_ref)}>
      <div><strong>{versionName(version.rule_ref)} · {version.name}</strong></div>
      <p>{statuses[version.status]} · {evaluationStatus(version)}</p>
      <button type="button" onClick={() => detail(version, open)}>详情<span className="sr-only"> {version.rule_ref.version}</span></button>
      {!version.scopes.length && <>
        {version.releases.map((release) => <p key={refKey(release.ref)}>{sceneName(release)} · {versionName(release.ref)}{release.active ? '' : '（未启用）'}</p>)}
        <button type="button" onClick={() => deploy(version, open)}>部署<span className="sr-only"> {version.rule_ref.version}</span></button>
      </>}
      {version.scopes.map((scope) => <div className="overview-history-scope" key={scope.launch_attempt_digest}>
        <p>{sceneName(scope.release)} · {versionName(scope.release.ref)}</p>
        {version.scopes.some((other) => other !== scope && refKey(other.release.ref) === refKey(scope.release.ref)) &&
          <p className="overview-note" title={scope.deployment_digest}>部署尾号 {scope.deployment_digest.slice(-12)}</p>}
        <ul>{scope.points.map((point) => <li key={JSON.stringify([point.deployment_digest, point.project, point.point])}
          title={`${point.project} / ${point.point}`}>{businessName(point.project)} / {businessName(point.point)}</li>)}</ul>
        <Metrics scope={scope} />
        <p>{launchStatus(scope)}</p>
        <button type="button" onClick={() => deploy(version, open, scope)}>部署<span className="sr-only"> {version.rule_ref.version} {sceneName(scope.release)}</span></button>
      </div>)}
    </li>)}
  </ul>;
}

function OverviewRow({ row, open }: { row: Schema['InspectionRow']; open: Open }) {
  const version = row.selected;
  const scope = version.scopes[0];
  const release = scope?.release ?? version.releases.find((item) => item.active);
  const label = algorithmName(version.name);
  const count = row.history.length + 1;
  const point = scope?.points[0];
  return <tr>
    <th scope="row">
      <details>
        <summary title={version.name}>
          <ChevronRight size={14} aria-hidden="true" />
          <span className="overview-algorithm">{label}</span>
          <span className="overview-version" title={version.rule_ref.version}>{versionName(version.rule_ref)}</span>
          {count > 1 && <span className="overview-note">共 {count} 版</span>}
        </summary>
        <History versions={[version, ...row.history]} open={open} />
      </details>
    </th>
    <td><span className={`overview-status ${version.status}`}>{statuses[version.status]}</span></td>
    <td>
      <div className="overview-scene" title={release?.name}>
        {release ? `${sceneName(release)} · ${versionName(release.ref)}` : '暂无启用场景'}
      </div>
      {point && <div className="overview-point" title={`${point.project} / ${point.point}`}>
        {businessName(point.project)} / {businessName(point.point)}
      </div>}
      <div className="overview-note">{row.coverage.points
        ? `${row.coverage.projects} 个项目 · ${row.coverage.points} 个点位`
        : '暂无可核验点位'}</div>
    </td>
    <td>
      <Metrics scope={scope} />
      <div className="overview-note">{scope && <>{versionName(version.rule_ref)} · {scope.coverage.points} 点位 · </>}{evaluationStatus(version)}</div>
    </td>
    <td className="overview-actions">
      <button type="button" aria-label={`详情 ${label} ${versionName(version.rule_ref)}`} onClick={() => detail(version, open)}>详情</button>
      <button type="button" aria-label={`部署 ${label} ${versionName(version.rule_ref)}`} onClick={() => deploy(version, open)}>部署</button>
    </td>
  </tr>;
}

export function Overview({ open, active }: { open: Open; active: boolean }) {
  const [data, setData] = useState<Schema['InspectionOverview']>();
  const [error, setError] = useState('');
  const [filter, setFilter] = useState<Filter>('all');
  useEffect(() => {
    if (!active) return;
    let current = true;
    setError('');
    void inspection.overview().then((result) => { if (current) setData(result); })
      .catch((err: unknown) => { if (current) { setData(undefined); setError(String(err)); } });
    return () => { current = false; };
  }, [active]);

  const visible = data?.rows.filter(({ selected }) => filter === 'all' || selected.status === filter);
  return <div className="inspection inspection-overview">
    <header className="panel inspection-head">
      <div><h1>巡检项全景工作台</h1><p>查看巡检算法的上线范围与评测情况。</p></div>
      <button type="button" className="primary-btn" onClick={() => open({ page: '算法工作台', create: true })}><Plus aria-hidden="true" />新增巡检项</button>
    </header>
    {error && <p role="alert" className="validation-error">{error}</p>}
    {!data && !error && <p role="status">正在读取巡检项…</p>}
    {data && <>
      <div className="inspection-kpis overview-kpis">
        <div className="panel"><p>巡检算法</p><strong>{data.algorithm_count}</strong><small>个</small></div>
        <div className="panel"><p>已覆盖项目与点位</p>
          <strong className="inspection-blue">{data.coverage?.projects ?? '—'}</strong><small>个项目</small>
          <strong className="inspection-blue">{data.coverage?.points ?? '—'}</strong><small>个点位</small>
          {data.unresolved_points > 0 && <p className="overview-note">{data.unresolved_points} 个点位缺绑定来源</p>}
          {!data.coverage && <p className="overview-note">部署或点位记录未接入</p>}
        </div>
        <div className="panel"><p>已上线算法评测达标</p>
          <strong className="inspection-green">{data.online_algorithms == null ? '—' : `${data.launch_passed_algorithms} / ${data.online_algorithms}`}</strong>
          <p className="overview-note">上线评测达标已核验 / 已核验上线</p>
          {data.online_algorithms != null && data.launch_passed_algorithms < data.online_algorithms &&
            <p className="overview-note">{data.online_algorithms - data.launch_passed_algorithms} 个算法的上线回执待核验</p>}
        </div>
      </div>
      <section className="panel overview-list">
        <div className="inspection-table-heading"><h2>巡检项全景清单</h2>
          <div className="overview-filters" role="group" aria-label="按上线状态筛选">
            {(Object.keys(filters) as Filter[]).map((key) => <button key={key} type="button"
              aria-pressed={filter === key} onClick={() => setFilter(key)}>{filters[key]}</button>)}
          </div>
          <span role="status" className="sr-only">显示 {visible?.length ?? 0} 个算法</span>
        </div>
        <Table name="巡检项全景清单" headings={['算法名称', '上线状态', '场景与点位', '上线评测性能', '操作']}>
          {visible?.map((row) => <OverviewRow key={row.selected.rule_ref.asset_id} row={row} open={open} />)}
          {!visible?.length && <tr><td colSpan={5}>没有符合条件的巡检算法。</td></tr>}
        </Table>
      </section>
    </>}
  </div>;
}
