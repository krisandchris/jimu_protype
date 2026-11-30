import { useEffect, useState } from 'react';
import { ArrowRight, FlaskConical, Plus, Rocket, TriangleAlert } from 'lucide-react';
import { inspection } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { refKey } from '../algorithm/ast';
import { AssetVersionRefChip, LifecycleBadge } from '../components';
import { Table } from './common';
import type { WorkbenchLink } from './common';
import './inspection.css';

const status = { passed: '达标', missing: '缺少评测', failed: '未达标' };

export function Overview({ open, active }: { open: (link: WorkbenchLink) => void; active: boolean }) {
  const [data, setData] = useState<Schema['InspectionOverview']>();
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');
  useEffect(() => {
    if (!active) return;
    let current = true;
    setError('');
    void inspection.overview().then((result) => { if (current) setData(result); })
      .catch((err: unknown) => { if (current) { setData(undefined); setError(String(err)); } });
    return () => { current = false; };
  }, [active]);

  const rows = data?.rows ?? [];
  const published = rows.filter((row) => row.lifecycle === 'published').length;
  const blocked = rows.filter((row) => row.offline.status !== 'passed');
  const visible = rows.filter((row) =>
    `${row.name} ${row.rule_ref.asset_id} ${row.rule_ref.version}`.toLowerCase().includes(filter.toLowerCase()));
  return <div className="inspection">
    <header className="panel inspection-head">
      <div><h1>巡检项全景工作台</h1><p>从规则、离线评测和场景版本追踪到已登记点位。</p></div>
      <div className="inspection-actions">
        <button className="primary-btn" onClick={() => open({ page: '算法工作台', compose: true })}><Plus />新增巡检项</button>
        <button className="soft-btn" onClick={() => open({ page: '评测中心' })}><FlaskConical />离线评测</button>
        <button className="soft-btn" onClick={() => open({ page: '场景与发布', create: true })}><Rocket />新建场景</button>
      </div>
    </header>
    {error && <p role="alert" className="validation-error">{error}</p>}
    {!data && !error && <p role="status">正在读取巡检项…</p>}
    {data && <>
      <div className="inspection-kpis">
        <div className="panel"><p>已配置规则版本</p><strong>{rows.length}</strong><small>{published} 份已发布</small></div>
        <div className="panel"><p>已配置点位</p><strong className="inspection-blue">{data.configured_points ?? '—'}</strong><small>{data.registered_deployments === null ? '部署登记未接入' : `${data.registered_deployments} 项宿主绑定`}</small></div>
        <div className="panel"><p>离线评测门禁通过</p><strong className="inspection-green">{rows.length - blocked.length} / {rows.length}</strong><small>按精确规则版本</small></div>
        <div className="panel"><p>评测门禁待办</p><strong>{blocked.length}</strong><small>缺少或未通过评测</small></div>
      </div>
      {blocked.length > 0 && <section className="inspection-warning">
        <div><h2><TriangleAlert size={16} />待办提醒 · {blocked.length} 份规则版本存在评测阻断</h2>
          <p>{blocked[0].name} · {blocked[0].rule_ref.asset_id}@{blocked[0].rule_ref.version} · {status[blocked[0].offline.status]}</p></div>
        <button className="soft-btn" onClick={() => open({ page: '评测中心', ref: blocked[0].rule_ref, dataset: blocked[0].offline.dataset_ref ?? undefined })}>核对评测 <ArrowRight /></button>
      </section>}
      <section className="panel">
        <div className="inspection-table-heading"><h2>巡检项全景清单</h2>
          <label>筛选规则 <input value={filter} placeholder="名称、标识或版本" onChange={(e) => setFilter(e.target.value)} /></label>
        </div>
        <Table name="巡检项全景清单" headings={['巡检项名称', '规则版本与状态', '离线评测门禁', '发布场景', '点位配置', '操作']}>
          {visible.map((row) => <tr key={refKey(row.rule_ref)}>
            <th scope="row"><strong>{row.name}</strong></th>
            <td><AssetVersionRefChip value={row.rule_ref} kind="rule" /><LifecycleBadge status={row.lifecycle} /></td>
            <td><span className={'validation-tag ' + row.offline.status}>{status[row.offline.status]}</span></td>
            <td>{row.releases.length ? row.releases.map((release) => <button className="inspection-link" key={refKey(release.ref)} onClick={() =>
              open({ page: '场景与发布', ref: release.ref })}>{release.name} @{release.ref.version}{release.active ? '' : ' · 未启用'}</button>) : '暂无关联发布'}</td>
            <td>{row.points.length ? `${new Set(row.points.map((point) => JSON.stringify([point.project, point.point]))).size} 个点位` : data.configured_points === null ? '配置未接入' : '暂无配置'}</td>
            <td className="inspection-row-actions">
              <button onClick={() => open({ page: '算法工作台', ref: row.rule_ref })}>规则</button>
              <button onClick={() => open({ page: '评测中心', ref: row.rule_ref, dataset: row.offline.dataset_ref ?? undefined })}>评测</button>
              {row.points.map((point) => <button key={JSON.stringify([point.deployment_digest, point.project, point.point])}
                aria-label={`策略 ${point.project} / ${point.point}`} onClick={() => open({ page: '部署与策略', point })}>策略 · {point.point}</button>)}
              {!row.points.length && row.releases.some((release) => release.active) && <button onClick={() =>
                open({ page: '部署与策略', ref: row.releases.find((release) => release.active)?.ref })}>部署</button>}
            </td>
          </tr>)}
          {!visible.length && <tr><td colSpan={6}>没有符合条件的规则版本。</td></tr>}
        </Table>
      </section>
    </>}
  </div>;
}
