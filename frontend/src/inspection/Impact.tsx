import { useEffect, useState } from 'react';
import { ArrowRight } from 'lucide-react';
import { inspection } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { refKey } from '../algorithm/ast';
import { AssetVersionRefChip } from '../components';
import { ObservationHostNotice } from '../capabilities/ObservationHostNotice';
import { Diagnostic, Table } from './common';
import type { WorkbenchLink } from './common';

type Version = Schema['VersionItem'];
const kinds: Record<Version['asset_type'], string> = {
  scenario: '场景', rule: '规则', subject: '主体', question: '问项', tool: '工具',
  ranking_policy: '排名策略', mapping_policy: '映射策略', prompt_master: '提示词母版', shared_component: '共享组件',
};
const changeText = { added: '新增', removed: '移除', modified: '修改' };

function DiffLines({ lines, label }: { lines: string[]; label: string }) {
  return <pre className="inspection-diff" aria-label={label}>
    {lines.map((line, index) => {
      const style = line === '--- ' || line === '+++ ' || line.startsWith('@@') ? 'context'
        : line.startsWith('-') ? 'removed' : line.startsWith('+') ? 'added' : 'context';
      return <code className={style} key={index}>{line}{'\n'}</code>;
    })}
  </pre>;
}

function AssetImpact({ revisions, open, kind }: {
  revisions: Version[]; open: (link: WorkbenchLink) => void; kind: Version['asset_type'];
}) {
  const [beforeKey, setBefore] = useState(revisions.length > 1 ? refKey(revisions[0].ref) : '');
  const [afterKey, setAfter] = useState(revisions.length ? refKey(revisions[revisions.length - 1].ref) : '');
  const [result, setResult] = useState<{ query: string; data?: Schema['InspectionDiff']; error?: string }>();
  const before = revisions.find((row) => refKey(row.ref) === beforeKey);
  const after = revisions.find((row) => refKey(row.ref) === afterKey);
  const query = JSON.stringify([beforeKey, afterKey]);
  useEffect(() => {
    if (!before || !after) return;
    const controller = new AbortController();
    void inspection.impact({ asset_type: kind, before: before.ref, after: after.ref }, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        if (refKey(data.diff.before) !== beforeKey || refKey(data.diff.after) !== afterKey) {
          throw new Error('差异回执与选择的版本不一致。');
        }
        setResult({ query, data });
      }).catch((err: unknown) => { if (!controller.signal.aborted) setResult({ query, error: String(err) }); });
    return () => controller.abort();
  }, [before, after, beforeKey, afterKey, kind, query]);
  const current = result?.query === query ? result : undefined;
  const data = current?.data;
  return <>
    <section className="panel inspection-head">
      <div><h2>精确版本</h2><p>以基准版核对锁定引用，再查看两版关联点位。</p></div>
      <div className="inspection-actions">
        <label>基准版本 <select value={beforeKey} onChange={(event) => { setResult(undefined); setBefore(event.target.value); }}>
          <option value="">无基线</option>{revisions.map((row) => <option value={refKey(row.ref)} key={refKey(row.ref)}>v{row.ref.version}</option>)}
        </select></label>
        <label>目标版本 <select value={afterKey} onChange={(event) => { setResult(undefined); setAfter(event.target.value); }}>
          {revisions.map((row) => <option value={refKey(row.ref)} key={refKey(row.ref)}>v{row.ref.version}</option>)}
        </select></label>
        {before && <AssetVersionRefChip value={before.ref} kind={kind} />}
        {after && after !== before && <AssetVersionRefChip value={after.ref} kind={kind} />}
      </div>
    </section>
    {!before && <p className="panel inspection-body">尚未选择基准版本。请选择同一资产的精确版本进行比较。</p>}
    {before && after && !current && <p role="status">正在核对两份版本与引用…</p>}
    {current?.error && <p role="alert" className="validation-error">{current.error}</p>}
    {data && <>
      <div className="inspection-kpis inspection-impact-kpis">
        <div className="panel"><p>关联配置点位</p><strong className="inspection-blue">{data.settings_status === 'available' && data.registry_status === 'available'
          ? new Set(data.points.map(({ point }) => JSON.stringify([point.project, point.point]))).size : '—'}</strong><small>按项目与点位去重</small></div>
        <div className="panel"><p>实际告警投递</p><strong>—</strong><small>未接入告警投递来源</small></div>
        <div className="panel"><p>版本切换校验</p><strong className={data.diff.switch_blocked ? 'inspection-red' : ''}>{beforeKey === afterKey ? '同一版本' : data.diff.switch_blocked ? '发现断链' : '无断链诊断'}</strong><small>{data.diff.broken_paths.length} 条后端诊断</small></div>
      </div>
      <div className="inspection-split">
        <section className="panel inspection-body"><h2>一、字段差异</h2>
          {data.fields.map((field) => <div key={field.field_key} className={`inspection-field-change ${field.change}`}><code>{field.field_key}</code><span>{changeText[field.change]}</span></div>)}
          {!data.fields.length && <p>没有问项输出字段变化。</p>}
          {!!data.diff.changes.length && <details><summary>查看声明字段差异</summary><DiffLines label="声明字段差异" lines={data.diff.changes} /></details>}
        </section>
        <section className="panel inspection-body"><h2>二、提示词行级 Diff</h2>
          {data.observation_diff && <>
            <ObservationHostNotice />
            <p className="inspection-prompt-metric">观察判据编排预览 · {data.observation_diff.before_character_count} → {data.observation_diff.after_character_count} 字
              {' · 变化 '}{new Intl.NumberFormat('zh-CN', { signDisplay: 'exceptZero' }).format(
                data.observation_diff.after_character_count - data.observation_diff.before_character_count)} 字</p>
            <p>问项指引、字段行与换行按 Unicode 码点计数。</p>
            {data.observation_diff.lines.length ? <details key={query} className="preview">
              <summary>查看观察判据编排行级差异</summary>
              <DiffLines label="观察判据编排行级差异" lines={data.observation_diff.lines} />
            </details>
              : <p>观察判据编排预览文字无变化。</p>}
          </>}
          {data.diff.prompt_diff.length > 0 && <details>
            <summary>已保存结构化提示词有改动 · 查看行级差异</summary>
            <DiffLines label="结构化提示词行级差异" lines={data.diff.prompt_diff} />
          </details>}
          {!data.observation_diff && !data.diff.prompt_diff.length && <p>结构化提示词无变化。</p>}
        </section>
      </div>
      <section className="panel"><h2 className="inspection-table-heading">三、基准版本关联规则与路径</h2>
        <Table name="基准版本关联规则与路径" headings={['精确规则版本', '字段', '引用路径', '诊断', '操作']}>
          {data.rule_paths.map((use, index) => <tr key={index}>
            <th scope="row"><AssetVersionRefChip value={use.source_ref} kind="rule" /></th><td><code>{use.field_key ?? '—'}</code></td>
            <td><code>{use.path}</code></td><td>{data.diff.broken_paths.filter((p) => p.path === use.path && refKey(p.rule_ref) === refKey(use.source_ref)
              && p.field_key === use.field_key).map((p) => p.reason).join('；') || '—'}</td>
            <td className="inspection-row-actions"><button onClick={() => open({ page: '算法工作台', ref: use.source_ref })}>查看规则 <ArrowRight size={13} /></button></td>
          </tr>)}
          {!data.rule_paths.length && <tr><td colSpan={5}>暂无关联规则路径。</td></tr>}
        </Table>
      </section>
      <section className="panel"><h2 className="inspection-table-heading">四、部署点位与潜在告警范围</h2>
        <Table name="部署点位与潜在告警范围" headings={['版本侧', '场景快照', '项目 / 点位', '配置时段', '配置告警级别', '操作']}>
          {data.points.map(({ point, release_ref, revision }, index) => <tr key={index}>
            <td>{revision === 'before' ? '基准版' : '目标版'}</td><td><AssetVersionRefChip value={release_ref} kind="scenario" /></td>
            <th scope="row">{point.project} / {point.point}</th><td>{point.schedule}</td><td>{point.alert_level}</td>
            <td className="inspection-row-actions"><button onClick={() => open({ page: '部署与策略', point, ref: release_ref })}>查看策略 <ArrowRight size={13} /></button></td>
          </tr>)}
          {!data.points.length && <tr><td colSpan={6}>{data.registry_status !== 'available' || data.settings_status !== 'available'
            ? '部署登记或点位配置来源未接入。' : '两份版本暂无已配置部署点位。'}</td></tr>}
        </Table>
      </section>
      <Diagnostic value={data} />
    </>}
  </>;
}

export function Impact({ open }: { open: (link: WorkbenchLink) => void }) {
  const [catalog, setCatalog] = useState<Version[]>();
  const [kind, setKind] = useState<Version['asset_type']>('question');
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    void inspection.versions().then((rows) => { if (active) {
      setCatalog(rows);
      setKind(rows.find((row) => row.asset_type === 'question')?.asset_type ?? rows[0]?.asset_type ?? 'question');
    } }).catch((err: unknown) => { if (active) setError(String(err)); });
    return () => { active = false; };
  }, []);
  const options = catalog?.filter((row) => row.asset_type === kind) ?? [];
  const ids = [...new Set(options.map((row) => row.ref.asset_id))];
  const id = ids.includes(selected) ? selected : ids[0];
  const revisions = options.filter((row) => row.ref.asset_id === id);
  return <div className="inspection">
    <header className="panel inspection-head">
      <div className="inspection-actions">
        <label>资产类型 <select value={kind} disabled={!catalog?.length} onChange={(event) => {
          const assetType = catalog?.find((row) => row.asset_type === event.target.value)?.asset_type;
          if (assetType) { setKind(assetType); setSelected(''); }
        }}>
          {[...new Set(catalog?.map((row) => row.asset_type))].map((value) => <option value={value} key={value}>{kinds[value]}</option>)}
        </select></label>
        <label>业务标识 <select value={id ?? ''} disabled={!ids.length} onChange={(event) => setSelected(event.target.value)}>
          {ids.map((value) => <option value={value} key={value}>{value}</option>)}
        </select></label>
      </div>
    </header>
    {error && <p role="alert" className="validation-error">{error}</p>}
    {!error && !catalog && <p role="status">正在读取版本目录…</p>}
    {catalog && !catalog.length && <p className="panel inspection-body">资产目录暂无可比较版本。</p>}
    {id && <AssetImpact key={JSON.stringify([kind, id])} revisions={revisions} kind={kind} open={open} />}
  </div>;
}
