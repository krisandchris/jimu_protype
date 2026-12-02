import { useState } from 'react';
import { refKey } from '../algorithm/ast';
import { operations } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { previewText } from '../previewFields';
import { usePreviewRead } from '../usePreviewRead';

type Bundle = Schema['CompiledBundle'];

export function N02RoutingEvidence({ bundle }: { bundle: Bundle }) {
  const [open, setOpen] = useState(false);
  return <details onToggle={(event) => {
    if (event.target === event.currentTarget) setOpen(event.currentTarget.open);
  }}>
    <summary>查看已验证的运行分流</summary>
    {open && <RoutingSources bundle={bundle} />}
  </details>;
}

function RoutingSources({ bundle }: { bundle: Bundle }) {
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
    {deployments.includes(deployment) && <RoutingFrames key={deployment} deployment={deployment} />}
  </>;
}

function RoutingFrames({ deployment }: { deployment: string }) {
  const reply = usePreviewRead(deployment, (signal) => operations.feedback({ deployment_digest: deployment }, signal));
  const [frame, setFrame] = useState('');
  if (!reply) return <p role="status">正在读取已验证的运行记录…</p>;
  if (reply.error) return <p role="alert">运行记录不可读。</p>;
  const points = reply.data?.points.filter((row) => row.deployment_digest === deployment) ?? [];
  const records = points.flatMap((point) => point.records.map((row) => ({
    key: JSON.stringify([point.project, point.point, row.execution_id]),
    label: previewText(`${point.project}/${point.point} · ${row.occurred_at}`),
    routing: row.routing,
  })));
  if (!records.length) return <p>近七天没有已验证的运行记录。</p>;
  const selected = records.find((row) => row.key === frame);
  const routing = selected?.routing;
  return <>
    <label className="edit-label">已验证运行帧<select value={frame} onChange={(event) => setFrame(event.target.value)}>
      <option value="">选择运行帧</option>
      {records.map(({ key, label }, index) => <option key={key} value={key}>{label} · 帧 {index + 1}</option>)}
    </select></label>
    {selected && (routing ? <dl>
      <dt>来源</dt><dd>运行归档</dd>
      <dt>路由模式</dt><dd>{routing.mode === 'subject' ? '主体路由'
        : routing.mode === 'rule_probability' ? '规则概率路由' : '历史回执未记录模式'}</dd>
      {routing.detected_subjects != null && <><dt>检出主体</dt><dd>{routing.detected_subjects}</dd></>}
      <dt>命中规则</dt><dd>{routing.matched_rules}</dd>
      <dt>分流的规则与主体组合</dt><dd>{routing.routed_subject_assignments}</dd>
    </dl> : <p>此帧没有可验证的 N02 分流回执。</p>)}
  </>;
}
