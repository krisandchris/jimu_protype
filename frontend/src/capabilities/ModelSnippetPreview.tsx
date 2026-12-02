import { useEffect, useState } from 'react';
import { capabilities } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { previewText, strings } from '../previewFields';

type Preview = Schema['ObservationPreview'];
export const observationCharacterLimit = 120;

export function CharacterCount({ count }: { count: number }) {
  return <span className={count > observationCharacterLimit ? 'snippet-count over' : 'snippet-count'}>
    {count} 字{count > observationCharacterLimit && ' · 超过 120 字'}
  </span>;
}

type PreviewProps = {
  exact: Schema['AssetVersionRef'];
  draftFields?: string;
  draftPrompt?: string;
  draftDefinition?: string;
  draftObservation?: Schema['ObservationQuestionV1'];
  compact?: boolean;
  countInSummary?: boolean;
  defaultOpen?: boolean;
};

export function ModelSnippetPreview(props: PreviewProps) {
  const { asset_id, version, content_hash } = props.exact;
  return <PreviewDisclosure key={JSON.stringify([asset_id, version, content_hash])} {...props} />;
}

function PreviewDisclosure({ exact, draftFields, draftPrompt, draftDefinition, draftObservation, compact = false, countInSummary = false, defaultOpen = false }: PreviewProps) {
  const { asset_id, version, content_hash } = exact;
  const [requested, setRequested] = useState(countInSummary || defaultOpen);
  const draft = draftFields !== undefined || draftPrompt !== undefined || draftDefinition !== undefined || draftObservation !== undefined;
  const key = JSON.stringify([asset_id, version, content_hash, draftFields, draftPrompt, draftDefinition, draftObservation]);
  const [reply, setReply] = useState<{ key: string; preview?: Preview; error?: string }>();
  useEffect(() => {
    if (!requested) return;
    const controller = new AbortController();
    async function read() {
      try {
        const preview = await capabilities.observationPreview({
          ref: { asset_id, version, content_hash },
          draft_fields: draftFields === undefined ? undefined : JSON.parse(draftFields),
          draft_prompt: draftPrompt === undefined ? undefined : JSON.parse(draftPrompt),
          draft_definition: draftDefinition,
          draft_observation: draftObservation,
        }, controller.signal);
        if (!controller.signal.aborted) setReply({ key, preview });
      } catch (error) {
        if (!controller.signal.aborted) setReply({ key, error: String(error) });
      }
    }
    const timer = window.setTimeout(() => void read(), draft ? 250 : 0);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [asset_id, version, content_hash, draftFields, draftPrompt, draftDefinition, draftObservation, draft, key, requested]);
  const current = reply?.key === key ? reply : undefined;
  const preview = current?.preview;
  const view = preview && {
    target: preview.model_definition ? previewText(preview.model_definition.target) : undefined,
    answers: strings(preview.model_definition?.output),
    guidance: strings(preview.snippet.guidance),
    lines: preview.snippet.lines.map(({ text }) => previewText(text)),
    needsCorrection: !!preview.snippet.diagnostics?.length,
    working: !!preview.working_copy,
  };

  return <details className="preview snippet-disclosure" open={defaultOpen || undefined} onToggle={(event) => {
    if (event.target === event.currentTarget && event.currentTarget.open) setRequested(true);
  }}>
    <summary>N04 问项与返回约束
      {countInSummary && <span className="snippet-summary-count">
        {preview ? <CharacterCount count={preview.snippet.character_count} />
          : current?.error ? '字数暂不可用' : '正在读取字数…'}
      </span>}
    </summary>
    {requested && <section className={compact ? 'model-snippet compact' : 'model-snippet'} aria-label="观察问题预览">
      {view ? <>
        {view.working && <p>未保存工作副本</p>}
        {view.needsCorrection && <p role="status">有观察指引需要修正后才能生成正式请求。</p>}
        {view.target && <p>{view.target}</p>}
        {view.answers.length > 0 && <p>返回枚举 · {view.answers.join('、')}</p>}
        {view.guidance.length > 0 && <pre className="snippet-text">{view.guidance.join('\n')}</pre>}
        {view.lines.length > 0 && <pre className="snippet-text" aria-label="期望输出字段">{view.lines.join('\n')}</pre>}
        <details><summary>技术元数据</summary><p><code>{asset_id}@{version}</code> · <code>{content_hash}</code></p></details>
      </> : current?.error ? <p role="alert">无法读取此版观察内容。{draft && '请检查未保存的声明。'}</p>
        : <p role="status">正在读取观察内容…</p>}
    </section>}
  </details>;
}
