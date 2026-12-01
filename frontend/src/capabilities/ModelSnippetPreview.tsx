import { useEffect, useId, useState } from 'react';
import { capabilities } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { EnumValueChips } from './EnumValueChips';
import { ObservationHostNotice, PromptDiagnostics } from './ObservationHostNotice';
import { AnswerProjection, SingleAnswerScope } from './SingleAnswerQuestion';

type Preview = Schema['ObservationPreview'];
type Field = Schema['ObservationContract']['output_fields'][number];
export const observationCharacterLimit = 120;

export function CharacterCount({ count }: { count: number }) {
  return <span className={count > observationCharacterLimit ? 'snippet-count over' : 'snippet-count'}>
    {count} 字{count > observationCharacterLimit && ' · 超过 120 字'}
  </span>;
}

function ContractField({ field }: { field: Field }) {
  return <li>
    <code>{field.field_key}</code> {field.name} · {field.data_type.kind} · {field.required ? '必填' : '选填'}
    {' · '}{field.nullable ? '允许空值' : '禁止空值'}
    {' · '}{field.unknown_allowed !== false ? '允许 unknown' : '禁止 unknown'}
    {field.data_type.kind === 'enum' && <EnumValueChips values={field.data_type.values} />}
    {!!field.nested_fields?.length && <ul>{field.nested_fields.map((child) => <ContractField key={child.field_key} field={child} />)}</ul>}
  </li>;
}

type PreviewProps = {
  exact: Schema['AssetVersionRef'];
  draftFields?: string;
  draftPrompt?: string;
  draftDefinition?: string;
  draftObservation?: Schema['ObservationQuestionV1'];
  draftPlatform?: { name: string; description: string };
  compact?: boolean;
  countInSummary?: boolean;
  singleAnswer?: boolean;
};

export function ModelSnippetPreview(props: PreviewProps) {
  const { asset_id, version, content_hash } = props.exact;
  return <PreviewDisclosure key={JSON.stringify([asset_id, version, content_hash])} {...props} />;
}

function PreviewDisclosure({ exact, draftFields, draftPrompt, draftDefinition, draftObservation, draftPlatform, compact = false, countInSummary = false, singleAnswer = false }: PreviewProps) {
  const { asset_id, version, content_hash } = exact;
  const id = useId();
  const [tab, setTab] = useState(0);
  const [requested, setRequested] = useState(countInSummary);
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
  const labels = [singleAnswer ? '单题模型片段' : '观察判据编排预览', '平台资产契约'];

  function snippet() {
    if (!preview) return current?.error
      ? <p role="alert">无法生成观察预览。{draft ? '请检查未保存的字段与观察指引。' : current.error}</p>
      : <p role="status">正在读取观察预览…</p>;
    if (preview.contract.single_answer) return <>
      {preview.working_copy && <p className="observation-draft-note">未保存工作副本 · 基线 {asset_id}@{version}</p>}
      {preview.model_definition && <AnswerProjection
        declared={preview.working_copy?.single_answer ?? preview.contract.single_answer}
        model={preview.model_definition} />}
      <pre className="snippet-text" aria-label="模型观察定义">{preview.snippet.text}</pre>
    </>;
    return <>
      <ObservationHostNotice />
      <PromptDiagnostics items={preview.snippet.diagnostics} />
      {preview.working_copy && <p className="observation-draft-note">未保存工作副本 · 基线 {asset_id}@{version}</p>}
      {!compact && <div className="snippet-meta">
        <span>问项指引、字段行与换行 · Unicode 码点</span>
        {!countInSummary && <CharacterCount count={preview.snippet.character_count} />}
      </div>}
      {preview.snippet.guidance.length > 0 && <div className="observation-guidance">
        <strong>题级执行指引</strong>
        <pre className="snippet-text">{preview.snippet.guidance.join('\n')}</pre>
      </div>}
      <pre className="snippet-text" aria-label="紧凑字段行">{preview.snippet.lines.map(({ text }) => text).join('\n')}</pre>
    </>;
  }

  return <details className="preview snippet-disclosure" onToggle={(event) => {
    if (event.currentTarget.open) setRequested(true);
  }}>
    <summary>{singleAnswer ? '单题模型片段与平台契约' : compact ? '观察判据编排预览' : '模型片段与平台契约预览'}
      {singleAnswer && <SingleAnswerScope />}
      {countInSummary && <span className="snippet-summary-count">
        {preview ? <CharacterCount count={preview.snippet.character_count} />
          : current?.error ? '字数暂不可用' : '正在读取字数…'}
      </span>}
    </summary>
    {requested && (compact ? <div className="model-snippet compact">{snippet()}</div> :
    <section className="model-snippet" aria-label="观察问题预览">
    <div role="tablist" aria-label="观察问题预览">
      {labels.map((label, index) => <button key={label} id={id + '-tab-' + index}
        type="button" role="tab" aria-selected={tab === index} tabIndex={tab === index ? 0 : -1}
        onClick={() => setTab(index)}
        onKeyDown={(event) => {
          const destinations: Record<string, number> = { ArrowLeft: 1 - index, ArrowRight: 1 - index, Home: 0, End: 1 };
          const next = destinations[event.key];
          if (next === undefined) return;
          event.preventDefault();
          setTab(next);
          document.getElementById(id + '-tab-' + next)?.focus();
        }}>{label}</button>)}
    </div>
    <div role="tabpanel" aria-labelledby={id + '-tab-0'} hidden={tab !== 0} tabIndex={tab === 0 ? 0 : undefined}>
      {snippet()}
    </div>
    <div role="tabpanel" aria-labelledby={id + '-tab-1'} hidden={tab !== 1}>
      {preview && <div className="snippet-contract">
        <p><strong>已保存资产契约</strong> · {preview.contract.name} · <code>{asset_id}@{version}</code></p>
        <p><code className="observation-digest">{preview.contract.ref.content_hash}</code></p>
        <p>题级观察定义 · {preview.contract.observation_definition}</p>
        {preview.contract.description && <p>{preview.contract.description}</p>}
        <ul>{preview.contract.output_fields.map((field) => <ContractField key={field.field_key} field={field} />)}</ul>
        <details><summary>完整字段校验声明</summary>
          <pre className="snippet-text">{JSON.stringify(preview.contract.output_fields, null, 2)}</pre>
        </details>
        <details><summary>已保存结构化提示词声明</summary>
          <pre className="snippet-text">{JSON.stringify(preview.contract.structured_prompt, null, 2)}</pre>
        </details>
        {draftPlatform && <div className="observation-draft-note">
          <p><strong>未保存平台信息</strong> · {draftPlatform.name}</p>
          {draftPlatform.description && <p>{draftPlatform.description}</p>}
        </div>}
        {preview.working_copy && <section className="observation-draft-note" aria-label="未保存工作副本">
          <p>未保存工作副本 · 基线引用 <code>{preview.working_copy.baseline_ref.asset_id}@{preview.working_copy.baseline_ref.version}</code></p>
          {preview.working_copy.output_fields && <details><summary>未保存字段</summary>
            <ul>{preview.working_copy.output_fields.map((field) => <ContractField key={field.field_key} field={field} />)}</ul>
          </details>}
          {preview.working_copy.structured_prompt && <p>结构化提示词有未保存改动。</p>}
          {preview.working_copy.single_answer && <pre className="snippet-text">{JSON.stringify(preview.working_copy.single_answer, null, 2)}</pre>}
          {preview.working_copy.observation_definition !== null && preview.working_copy.observation_definition !== undefined &&
            <p>未保存任务描述 · {preview.working_copy.observation_definition}</p>}
        </section>}
      </div>}
    </div>
    </section>)}
  </details>;
}
