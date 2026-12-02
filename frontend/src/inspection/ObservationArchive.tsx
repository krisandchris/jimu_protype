import { useEffect, useState } from 'react';
import { operations } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { AssetVersionRefChip } from '../components';
import { N04ModelInput } from '../capabilities/N04ModelInput';
import { previewText } from '../previewFields';

type Request = Schema['ObservationArchiveRequest'];
type Receipt = Schema['ArchivedObservationAttempt'];
type Archive = Schema['ObservationArchive'];

const origin = { live: '实发 HTTP', offline_sample: '离线样本', replay: '历史回放' };
const outcomes = { response: '收到回包', timeout: '传输超时', unavailable: '传输不可用' };
const invocation = {
  succeeded: '调用已解析', request_failed: '请求失败', parse_failed: '解析失败', processing_failed: '处理失败',
};
const reconciliation = {
  completed: '对账完成', partial_completed: '部分对账完成',
  unavailable: '对账不可用', reconciliation_failed: '对账失败',
};
const unavailable = {
  exchange: '缺少物理交换回执', image: '原图附件缺失或不可校验',
  request: '出站载荷缺失或不可校验',
  logical: '逻辑请求文件缺失或不可校验',
};

function useArchive(scope: Request, open: boolean, attempt?: string) {
  const { deployment_digest, project, point, execution_id } = scope;
  const key = JSON.stringify([deployment_digest, project, point, execution_id, attempt]);
  const [state, setState] = useState<{ key: string; view?: Archive; error?: true }>();
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    void operations.observationArchive({
      deployment_digest, project, point, execution_id, attempt,
    }, controller.signal).then((view) => {
      if (controller.signal.aborted) return;
      if (view.execution_id !== execution_id || view.deployment_digest !== deployment_digest
          || (view.detail && view.detail.archive_id !== attempt)) throw new Error('归档身份不符');
      setState({ key, view });
    }).catch(() => { if (!controller.signal.aborted) setState({ key, error: true }); });
    return () => controller.abort();
  }, [deployment_digest, project, point, execution_id, attempt, open, key]);
  return state?.key === key ? state : undefined;
}

export function ObservationArchive({ scope }: { scope: Request }) {
  const [requested, setRequested] = useState(false);
  const result = useArchive(scope, requested);
  const view = result?.view;
  return <details className="n04-archive" onToggle={(event) => {
    if (event.currentTarget.open) setRequested(true);
  }}>
    <summary>查看此帧 N04 物理分片与重试</summary>
    {requested && !result && <p role="status">正在按精确任务和部署核对归档…</p>}
    {result?.error && <p role="alert">此记录的 N04 归档不可读取或未通过校验。</p>}
    {view && <>
      <details><summary>技术元数据</summary>
        <p>帧 <code>{view.execution_id}</code> · {view.protocol ?? 'N04 协议未记录'}</p>
      </details>
      {view.status === 'missing' && <p>点位索引有此帧，执行归档文件缺失。</p>}
      {view.status === 'legacy_protocol' && <p>历史 N04 协议。以下按历史调用与回执展示，坐标分片层级不适用。</p>}
      {view.preparation_issue && <p>准备阶段失败 · <code>{previewText(view.preparation_issue)}</code></p>}
      {!view.attempts.length && view.status !== 'missing' && <p>此帧没有 N04 调用记录。</p>}
      {view.attempts.map((receipt) => <Attempt key={receipt.archive_id} receipt={receipt} scope={scope} />)}
    </>}
  </details>;
}

function ArchiveText({ title, text }: { title: string; text: string }) {
  return <details><summary>{title}</summary><pre className="snippet-text">{text}</pre></details>;
}

function Attempt({ scope, receipt }: { scope: Request; receipt: Receipt }) {
  const [requested, setRequested] = useState(false);
  const result = useArchive(scope, requested, receipt.archive_id);
  const detail = result?.view?.detail;
  return <details className="n04-attempt" onToggle={(event) => { if (event.currentTarget.open) setRequested(true); }}>
    <summary>{receipt.shard === null ? 'N04 调用' : `分片 ${receipt.shard + 1}`} · 尝试 {receipt.attempt} · {
      receipt.origin ? origin[receipt.origin] : '无物理交换回执'
    } · <span>HTTP 传输 · {receipt.http_status ?? (receipt.outcome ? outcomes[receipt.outcome] : '未记录')}</span>
      {' · '}<span>N04 处理 · {receipt.invocation_status ? invocation[receipt.invocation_status] : '未记录'}
        {receipt.reconciliation_status && ` / ${reconciliation[receipt.reconciliation_status]}`}
        {receipt.issue && <> · <code>{previewText(receipt.issue)}</code></>}
      </span>
    </summary>
    {requested && !result && <p role="status">正在读取此尝试的归档附件…</p>}
    {result?.error && <p role="alert">无法读取此尝试的归档。</p>}
    {result?.view && !detail && <p>此尝试的归档文件缺失。</p>}
    {detail && <>
      <details><summary>技术元数据</summary>
        <dl>
          <dt>物理归档 ID</dt><dd><code>{receipt.archive_id}</code></dd>
          <dt>运行尝试 ID</dt><dd><code>{receipt.attempt_id}</code></dd>
          <dt>逻辑请求摘要</dt><dd><code>{receipt.logical_request_digest}</code></dd>
          <dt>出站载荷摘要</dt><dd><code>{receipt.request_digest ?? '—'}</code></dd>
          <dt>原始回包摘要</dt><dd><code>{receipt.response_digest ?? '—'}</code></dd>
          <dt>原图摘要</dt><dd><code>{detail.image_digest}</code></dd>
        </dl>
      </details>
      {detail.unavailable.some((item) => item !== 'response') && <ul>{detail.unavailable
        .filter((item) => item !== 'response').map((item) => <li key={item}>{unavailable[item]}</li>)}</ul>}
      {detail.request ? <N04ModelInput payload={detail.request} detail={detail} />
        : detail.image && <details><summary>原图 · 归档附件</summary><img loading="lazy" src={detail.image} alt="此帧归档中的 N04 原图" /></details>}
      {detail.response_status === 'displayable' && (detail.response_error_description ? <details>
        <summary>已归档服务错误 · 安全说明</summary>
        <p><code>{detail.response_error_code}</code> · {detail.response_error_description}</p>
      </details> : detail.response_text !== null && <ArchiveText title="技术元数据 · 归档模型回包文本" text={detail.response_text} />)}
      {detail.response_status === 'undisplayable' && <p>回包已归档，内容不可展示。</p>}
      {detail.response_status === 'missing' && <p>归档回包文件缺失。</p>}
      {detail.response_status === 'unverifiable' && <p>归档回包文件不可读取或摘要校验失败。</p>}
      {detail.response_status === 'not_recorded' && <p>此尝试无已记录的回包。</p>}
      {!!detail.targets.length && <details><summary>技术元数据 · 对象与精确题目映射</summary>
        <ul>{detail.targets.map((target) => <li key={target.i}>
          <strong>i={target.i} · {target.target_instance_id ?? '整图'}</strong>
          <ul>{target.q.map((q) => <li key={q}><code>{q}</code>{' '}{detail.questions[q] &&
            <AssetVersionRefChip kind="question" value={detail.questions[q].ref} />}</li>)}</ul>
        </li>)}</ul>
      </details>}
    </>}
  </details>;
}
