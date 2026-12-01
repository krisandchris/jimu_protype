import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ChevronRight } from 'lucide-react';
import { inspection } from '../api/workbench';
import type { Schema } from '../api/workbench';
import type { MouseEvent } from 'react';
import { ListSearch, matchesSearch, SegmentedControl } from '../components';
import { workbenchHref } from '../workbenchRoutes';
import { refKey } from '../algorithm/ast';
import { Table } from './common';
import type { WorkbenchLink } from './common';
import './inspection.css';

type Version = Schema['OverviewVersion'];
type Scope = Schema['OverviewScope'];
type Open = (link: WorkbenchLink, event?: MouseEvent<HTMLAnchorElement>) => void;
const filters = [
  { value: 'all', label: '全部' },
  { value: 'online', label: '已上线' },
  { value: 'pending', label: '待上线' },
] as const;
type Filter = (typeof filters)[number]['value'];
export type OverviewState = {
  query?: string;
  filter?: Filter;
  expanded?: string[];
  scrollTop?: number;
  scrollLeft?: number;
  trigger?: string;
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

function DetailLink({ version, open, label, from }: { version: Version; open: Open; label: string; from: 'row' | 'history' }) {
  const target = { page: '算法工作台', ref: version.rule_ref } as const;
  return <a className="overview-detail" data-overview-trigger={JSON.stringify([from, refKey(version.rule_ref)])}
    href={workbenchHref(target.page, target)}
    aria-label={`详情 ${label} ${versionName(version.rule_ref)}`} onClick={(event) => open(target, event)}>详情</a>;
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
      <DetailLink version={version} open={open} label={algorithmName(version.name)} from="history" />
      {!version.scopes.length && <>
        {version.releases.map((release) => <p key={refKey(release.ref)}>{sceneName(release)} · {versionName(release.ref)}{release.active ? '' : '（未启用）'}</p>)}
      </>}
      {version.scopes.map((scope) => <div className="overview-history-scope" key={scope.launch_attempt_digest}>
        <p>{sceneName(scope.release)} · {versionName(scope.release.ref)}</p>
        {version.scopes.some((other) => other !== scope && refKey(other.release.ref) === refKey(scope.release.ref)) &&
          <p className="overview-note" title={scope.deployment_digest}>部署尾号 {scope.deployment_digest.slice(-12)}</p>}
        <ul>{scope.points.map((point) => <li key={JSON.stringify([point.deployment_digest, point.project, point.point])}
          title={`${point.project} / ${point.point}`}>{businessName(point.project)} / {businessName(point.point)}</li>)}</ul>
        <Metrics scope={scope} />
        <p>{launchStatus(scope)}</p>
      </div>)}
    </li>)}
  </ul>;
}

function OverviewRow({ row, open, expanded, onToggle }: {
  row: Schema['InspectionRow']; open: Open; expanded: boolean; onToggle: (assetId: string, open: boolean) => void;
}) {
  const version = row.selected;
  const scope = version.scopes[0];
  const release = scope?.release ?? version.releases.find((item) => item.active);
  const label = algorithmName(version.name);
  const count = row.history.length + 1;
  const point = scope?.points[0];
  return <tr>
    <th scope="row">
      <details open={expanded} data-overview-row={version.rule_ref.asset_id}
        onToggle={(event) => onToggle(version.rule_ref.asset_id, event.currentTarget.open)}>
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
      <DetailLink version={version} open={open} label={label} from="row" />
    </td>
  </tr>;
}

export function Overview({ open, saved, save, restoreFocus }: {
  open: Open;
  saved?: OverviewState;
  save: (change: OverviewState) => void;
  restoreFocus: boolean;
}) {
  const [data, setData] = useState<Schema['InspectionOverview']>();
  const [error, setError] = useState('');
  const [filter, setFilter] = useState<Filter>(saved?.filter ?? 'all');
  const [query, setQuery] = useState(saved?.query ?? '');
  const [expanded, setExpanded] = useState(saved?.expanded ?? []);
  const openRows = useRef(expanded);
  const table = useRef<HTMLDivElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const restore = useRef(saved);

  useEffect(() => {
    let current = true;
    void inspection.overview().then((result) => { if (current) setData(result); })
      .catch((err: unknown) => { if (current) setError(String(err)); });
    return () => { current = false; };
  }, []);

  useLayoutEffect(() => {
    const region = table.current;
    const previous = restore.current;
    if (!region || !previous) return;
    restore.current = undefined;
    region.scrollTop = previous.scrollTop ?? 0;
    region.scrollLeft = previous.scrollLeft ?? 0;
    const focused = document.activeElement;
    if (!restoreFocus || (focused !== document.body && focused?.tagName !== 'H1')) return;
    const trigger = Array.from(region.querySelectorAll<HTMLAnchorElement>('a[data-overview-trigger]'))
      .find((anchor) => anchor.dataset.overviewTrigger === previous.trigger && !anchor.closest('details:not([open])'));
    if (trigger) {
      trigger.focus({ preventScroll: true });
      const bounds = trigger.getBoundingClientRect();
      const scroller = region.getBoundingClientRect();
      const header = region.querySelector('thead')?.getBoundingClientRect().height ?? 0;
      if (bounds.top < scroller.top + header) region.scrollTop -= scroller.top + header - bounds.top;
      else if (bounds.bottom > scroller.bottom) region.scrollTop += bounds.bottom - scroller.bottom;
      if (bounds.left < scroller.left) region.scrollLeft -= scroller.left - bounds.left;
      else if (bounds.right > scroller.right) region.scrollLeft += bounds.right - scroller.right;
    } else {
      root.current?.querySelector<HTMLInputElement>('input[type=search]')?.focus({ preventScroll: true });
    }
  }, [data, restoreFocus]);

  function openDetail(link: WorkbenchLink, event?: MouseEvent<HTMLAnchorElement>) {
    if (event && event.button === 0 && !event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey && table.current) {
      const region = table.current;
      const rendered = Array.from(region.querySelectorAll<HTMLDetailsElement>('details[data-overview-row]'));
      const renderedIds = new Set(rendered.map((details) => details.dataset.overviewRow));
      save({
        trigger: event.currentTarget.dataset.overviewTrigger,
        scrollTop: region.scrollTop,
        scrollLeft: region.scrollLeft,
        expanded: [...openRows.current.filter((id) => !renderedIds.has(id)),
          ...rendered.flatMap((details) => details.open && details.dataset.overviewRow ? [details.dataset.overviewRow] : [])],
      });
    }
    open(link, event);
  }

  function toggle(assetId: string, next: boolean) {
    const current = openRows.current;
    if (next === current.includes(assetId)) return;
    const values = next ? [...current, assetId] : current.filter((id) => id !== assetId);
    openRows.current = values;
    setExpanded(values);
    save({ expanded: values });
  }

  const visible = data?.rows.filter(({ selected }) => {
    const online = selected.status === 'online';
    return (filter === 'all' || online === (filter === 'online')) &&
      matchesSearch(query, algorithmName(selected.name), selected.name, selected.rule_ref.asset_id);
  });
  return <div className="inspection inspection-overview" ref={root}>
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
        <div className="inspection-table-heading overview-toolbar">
          <h2>巡检项全景清单</h2>
          <SegmentedControl label="按上线状态筛选" options={filters} value={filter} select={(value) => { setFilter(value); save({ filter: value }); }} />
          <ListSearch label="搜索巡检算法" value={query} onChange={(value) => { setQuery(value); save({ query: value }); }} />
          <span role="status" className="sr-only">显示 {visible?.length ?? 0} 个算法</span>
        </div>
        <Table name="巡检项全景清单" containerRef={table}
          onScroll={({ currentTarget }) => save({ scrollTop: currentTarget.scrollTop, scrollLeft: currentTarget.scrollLeft })}
          headings={['算法名称', '上线状态', '场景与点位', '上线评测性能', '操作']}>
          {visible?.map((row) => <OverviewRow key={row.selected.rule_ref.asset_id} row={row} open={openDetail}
            expanded={expanded.includes(row.selected.rule_ref.asset_id)} onToggle={toggle} />)}
          {!visible?.length && <tr><td colSpan={5}>没有符合条件的巡检算法。</td></tr>}
        </Table>
      </section>
    </>}
  </div>;
}
