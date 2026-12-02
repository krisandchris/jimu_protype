import { useState } from 'react';
import { refKey } from '../algorithm/ast';
import { questionInputs } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { previewText } from '../previewFields';
import { usePreviewRead } from '../usePreviewRead';
import { N04ModelInput } from './N04ModelInput';
import { N04ReadError, N04Select } from './N04InputPreview';

type Scope = Schema['QuestionArchiveScope'];
type Source = Schema['QuestionArchiveSource'];
type Ref = Schema['AssetVersionRef'];

function sourceKey(row: Source) {
  return JSON.stringify([row.deployment_digest, row.project, row.point]);
}

export function N04QuestionArchive({ exact }: { exact: Ref }) {
  const reply = usePreviewRead(refKey(exact), (signal) => questionInputs.archiveSources(exact, signal));
  const [source, setSource] = useState('');
  if (reply?.error) return <N04ReadError error={reply.error} />;
  if (!reply?.data) return <p role="status">正在查找精确版本的归档来源…</p>;
  if (!reply.data.configured) return <p>当前环境未提供部署登记或运行归档索引。</p>;
  const { sources } = reply.data;
  if (!sources.length) return <p>没有包含此精确问题版本的可读部署点位。</p>;
  const selected = sources.find((row) => sourceKey(row) === source);
  return <>
    <N04Select label="场景发布 · 部署 · 点位" value={source} change={setSource}>
      <option value="">选择归档来源</option>
      {sources.map((row, index) => <option key={sourceKey(row)} value={sourceKey(row)}>
        {row.release_ref.asset_id}@{row.release_ref.version} · 部署 {index + 1} · {row.project}/{row.point}
      </option>)}
    </N04Select>
    {selected && <Frames key={source} scope={{
      question_ref: selected.question_ref, binding_attempt: selected.binding_attempt,
      deployment_digest: selected.deployment_digest, point: selected.point, project: selected.project,
    }} />}
  </>;
}

function Frames({ scope }: { scope: Scope }) {
  const reply = usePreviewRead(JSON.stringify(scope), (signal) => questionInputs.frames(scope, signal));
  const [frame, setFrame] = useState('');
  if (reply?.error) return <N04ReadError error={reply.error} />;
  if (!reply?.data) return <p role="status">正在读取点位的运行帧…</p>;
  if (reply.data.status === 'source_missing') return <p>运行索引缺失或未通过校验。</p>;
  if (!reply.data.frames.length) return <p>此点位近七天没有可读运行帧。</p>;
  return <>
    <N04Select label="运行帧" value={frame} change={setFrame}>
      <option value="">选择运行帧</option>
      {reply.data.frames.map((row) => <option key={row.execution_id} value={row.execution_id}>
        {row.execution_id} · {row.occurred_at}
      </option>)}
    </N04Select>
    {frame && <Attempts key={frame} scope={scope} frame={frame} />}
  </>;
}

function Attempts({ scope, frame }: { scope: Scope; frame: string }) {
  const reply = usePreviewRead(frame, (signal) => questionInputs.archive({ ...scope, execution_id: frame }, signal));
  const [shard, setShard] = useState('');
  const [attempt, setAttempt] = useState('');
  if (reply?.error) return <N04ReadError error={reply.error} />;
  if (!reply?.data) return <p role="status">正在核对帧的 N04 尝试…</p>;
  const { archive } = reply.data;
  if (archive.execution_id !== frame || archive.deployment_digest !== scope.deployment_digest) {
    return <p role="alert">归档帧身份校验失败。</p>;
  }
  if (archive.status === 'missing') return <p>点位索引记录了此帧，执行归档文件缺失。</p>;
  const shards = [...new Set(archive.attempts.map((row) => row.shard))];
  const choices = archive.attempts.filter((row) => String(row.shard) === shard);
  const receipt = choices.find((row) => row.archive_id === attempt);
  return <>
    {archive.status === 'legacy_protocol' && <p>历史 N04 协议 · 按历史联合调用显示。</p>}
    {archive.preparation_issue && <p>准备阶段未完成 · <code>{previewText(archive.preparation_issue)}</code></p>}
    {!shards.length ? <p>此帧尚无 N04 出站尝试记录。</p> : <>
      <N04Select label="分片或联合调用" value={shard} change={(value) => { setShard(value); setAttempt(''); }}>
        <option value="">选择分片或联合调用</option>
        {shards.map((value) => <option key={String(value)} value={String(value)}>
          {value === null ? '历史联合调用' : `分片 ${value + 1}`}
        </option>)}
      </N04Select>
      {choices.length > 0 && <N04Select label="尝试" value={attempt} change={setAttempt}>
        <option value="">选择尝试</option>
        {choices.map((row) => <option key={row.archive_id} value={row.archive_id}>
          尝试 {row.attempt} · {row.http_status ?? '无 HTTP 状态'}
        </option>)}
      </N04Select>}
      {receipt && <ArchivedInput key={attempt} scope={scope} frame={frame} receipt={receipt} />}
    </>}
  </>;
}

function ArchivedInput({ scope, frame, receipt }: {
  scope: Scope; frame: string; receipt: Schema['ArchivedObservationAttempt'];
}) {
  const attempt = receipt.archive_id;
  const reply = usePreviewRead(attempt, (signal) => questionInputs.archive({ ...scope, execution_id: frame, attempt }, signal));
  if (reply?.error) return <N04ReadError error={reply.error} />;
  if (!reply?.data) return <p role="status">正在读取此尝试的出站载荷…</p>;
  const { archive, short_key, question_index, legacy_target_indices } = reply.data;
  if (archive.execution_id !== frame || archive.deployment_digest !== scope.deployment_digest
      || (archive.detail && archive.detail.archive_id !== attempt)) {
    return <p role="alert">归档尝试身份校验失败。</p>;
  }
  const detail = archive.detail;
  if (!detail) return <p>此尝试的归档详情缺失。</p>;
  const selectedTargets = detail.targets.filter((row) => short_key && row.q.includes(short_key));
  return <div className="n04-archived-input">
    <p>{receipt.origin === 'live' ? '实发 HTTP · 已校验归档'
      : receipt.origin === 'replay' ? '历史回放 · 已校验归档'
        : receipt.origin === 'offline_sample' ? '离线样本 · 已校验归档' : '缺少物理交换回执，无法确认实发。'}</p>
    {short_key && <p>本题 <code>{short_key}</code> · {selectedTargets.length
      ? selectedTargets.map((row) => `i=${row.i}${row.i === 0 ? ' 整图' : ''}`).join('、')
      : '在此片题库内，此片没有本题任务。'}</p>}
    {archive.status === 'legacy_protocol' && <p>本题 <code>question_index={question_index}</code> · {
      legacy_target_indices?.length ? legacy_target_indices.map((i) => `target_index=${i}`).join('、')
        : legacy_target_indices ? '此历史调用没有本题任务。' : '本题任务位置无法核对。'
    }</p>}
    {detail.unavailable.includes('logical') && <p>逻辑请求文件缺失或不可校验。</p>}
    {detail.unavailable.includes('image') && <p>归档原图附件缺失或不可校验。</p>}
    {detail.request ? <N04ModelInput payload={detail.request} detail={detail} /> : <>
      {receipt.request_digest && <p>出站载荷缺失或未通过校验。</p>}
      {detail.image && <img src={detail.image} alt="此尝试的归档原图" loading="lazy" />}
    </>}
  </div>;
}
