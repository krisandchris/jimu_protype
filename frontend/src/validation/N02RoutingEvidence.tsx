import { useState } from 'react';
import { refKey } from '../algorithm/ast';
import { operations } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { previewText } from '../previewFields';
import { usePreviewRead } from '../usePreviewRead';

type Bundle = Schema['CompiledBundle'];
type Ref = Schema['AssetVersionRef'];
type Labels = { rule: (ref: Ref) => string | undefined; subject: (ref: Ref) => string | undefined };

export function N02RoutingEvidence({ bundle, labels }: { bundle: Bundle; labels: Labels }) {
  const [open, setOpen] = useState(false);
  return <details onToggle={(event) => {
    if (event.target === event.currentTarget) setOpen(event.currentTarget.open);
  }}>
    <summary>查看已验证的运行分流</summary>
    {open && <RoutingSources bundle={bundle} labels={labels} />}
  </details>;
}

function RoutingSources({ bundle, labels }: { bundle: Bundle; labels: Labels }) {
  const reply = usePreviewRead(bundle.bundle_hash, (signal) => operations.list(signal));
  const [deployment, setDeployment] = useState('');
  if (!reply) return <p role="status">正在读取部署点位…</p>;
  if (reply.error) return <p role="alert">当前无法读取运行分流来源。</p>;
  if (!reply.data?.feedback_index_configured) return <p>运行记录来源未配置。</p>;
  const deployments = [...new Set(reply.data.attempts.flatMap(({ trace }) => {
    const { build, binding } = trace;
    return build.bundle_digest === bundle.bundle_hash && refKey(build.release_ref) === refKey(bundle.source_snapshot_ref)
      && 'deployment_digest' in binding.outcome ? [binding.outcome.deployment_digest] : [];
  }))];
  if (!deployments.length) return <p>此精确编译尚无可读部署。</p>;
  return <>
    <label className="edit-label">运行部署<select value={deployment} onChange={(event) => setDeployment(event.target.value)}>
      <option value="">选择运行部署</option>
      {deployments.map((value, index) => <option key={value} value={value}>部署 {index + 1}</option>)}
    </select></label>
    {deployments.includes(deployment) && <RoutingFrames key={deployment} deployment={deployment} labels={labels} />}
  </>;
}

function RoutingFrames({ deployment, labels }: { deployment: string; labels: Labels }) {
  const reply = usePreviewRead(deployment, (signal) => operations.feedback({ deployment_digest: deployment }, signal));
  const [frame, setFrame] = useState('');
  if (!reply) return <p role="status">正在读取已验证的运行记录…</p>;
  if (reply.error) return <p role="alert">运行记录来源不可读。</p>;
  const points = reply.data?.points.filter((row) => row.deployment_digest === deployment) ?? [];
  if (!points.length) return <p>此部署暂无可读点位。</p>;
  const records = points.flatMap((point) => {
    const label = previewText(`${point.project}/${point.point}`);
    return [
      ...point.records.map((row) => ({
        key: JSON.stringify([point.project, point.point, row.execution_id]),
        label: `${label} · ${previewText(row.occurred_at)}`,
        status: 'verified' as const,
        routing: row.routing,
      })),
      ...point.unverifiable_ids.map((id) => ({
        key: JSON.stringify([point.project, point.point, id]), label,
        status: 'missing' as const, routing: undefined,
      })),
    ];
  });
  const selected = records.find((row) => row.key === frame);
  const routing = selected?.routing;
  return <>
    <ul aria-label="点位归档状态">{points.map((point) => <li key={JSON.stringify([point.project, point.point])}>
      {previewText(`${point.project}/${point.point}`)} · {
        point.status === 'source_missing' ? '运行来源未配置' :
        point.status === 'coverage_missing' ? '近七天覆盖未核实' :
        point.status === 'zero' ? '近七天无运行' :
        point.status === 'partial' ? (point.unverifiable_ids.length ? '部分运行归档缺件或校验失败' : '近七天覆盖不完整') :
        '运行归档已验证'
      }
    </li>)}</ul>
    {records.length > 0 && <label className="edit-label">运行帧<select value={frame} onChange={(event) => setFrame(event.target.value)}>
      <option value="">选择运行帧</option>
      {records.map(({ key, label, status }, index) => <option key={key} value={key}>
        {label} · 帧 {index + 1}{status === 'missing' ? ' · 缺件或校验失败' : ''}
      </option>)}
    </select></label>}
    {selected?.status === 'missing' && <p>此帧有索引记录，运行归档缺件或未通过校验。</p>}
    {selected?.status === 'verified' && !routing && <p>此已验证帧没有 N02 分流回执。</p>}
    {routing && <>
      <dl>
        <dt>来源</dt><dd>选中帧的已验证运行归档</dd>
        <dt>实际路由模式</dt><dd>{routing.mode === 'subject' ? '主体路由'
          : routing.mode === 'rule_probability' ? '规则概率路由' : '回执未记录模式'}</dd>
        {routing.mode === 'rule_probability' && <>
          <dt>该帧主体阈值</dt><dd>{routing.subject_threshold ?? '未记录'}</dd>
          <dt>该帧规则阈值</dt><dd>{routing.rule_threshold ?? '未记录'}</dd>
        </>}
        {routing.detected_subjects != null && <><dt>检出主体</dt><dd>{routing.detected_subjects}</dd></>}
        <dt>命中规则</dt><dd>{routing.matched_rules}</dd>
        <dt>分流的规则与主体组合</dt><dd>{routing.routed_subject_assignments}</dd>
      </dl>
      {routing.mode === 'subject' && (routing.native_subject_gates?.length
        ? <ul aria-label="该帧已安装主体门槛">{routing.native_subject_gates.map((gate, index) =>
          <li key={index}>{previewText(gate.label)} · 门槛 {Number.isInteger(gate.threshold) ? gate.threshold.toFixed(1) : gate.threshold} · 裕量 {gate.margin}</li>)}</ul>
        : <p>此帧的已安装标签门槛和裕量无法从归档核实。</p>)}
      {routing.matches.length ? <table>
        <caption>此帧的命中规则与分流主体</caption>
        <thead><tr><th scope="col">命中规则</th><th scope="col">分流主体</th></tr></thead>
        <tbody>{routing.matches.map((match, index) => <tr key={index}>
          <td>{labels.rule(match.rule_ref) ?? '精确规则未解析'}</td>
          <td>{match.subject_refs.map((ref) => labels.subject(ref) ?? '精确主体未解析').join('、')}</td>
        </tr>)}</tbody>
      </table> : <p>有效回执 · 零规则命中。</p>}
    </>}
  </>;
}
