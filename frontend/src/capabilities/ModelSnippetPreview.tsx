import { useEffect, useId, useState } from 'react';
import { capabilities } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { EnumValueChips } from './EnumValueChips';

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

export function ModelSnippetPreview({ exact, draftFields, compact = false, contractEditor }: {
  exact: Schema['AssetVersionRef'];
  draftFields?: string;
  compact?: boolean;
  contractEditor?: React.ReactNode;
}) {
  const { asset_id, version, content_hash } = exact;
  const id = useId();
  const [tab, setTab] = useState(0);
  const key = JSON.stringify([asset_id, version, content_hash, draftFields]);
  const [reply, setReply] = useState<{ key: string; preview?: Preview; error?: string }>();
  useEffect(() => {
    const controller = new AbortController();
    async function read() {
      try {
        const preview = await capabilities.observationPreview({
          ref: { asset_id, version, content_hash },
          draft_fields: draftFields === undefined ? undefined : JSON.parse(draftFields),
        }, controller.signal);
        if (!controller.signal.aborted) setReply({ key, preview });
      } catch (error) {
        if (!controller.signal.aborted) setReply({ key, error: String(error) });
      }
    }
    const timer = window.setTimeout(() => void read(), draftFields === undefined ? 0 : 250);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [asset_id, version, content_hash, draftFields, key]);
  const current = reply?.key === key ? reply : undefined;
  const preview = current?.preview;
  const labels = ['模型接收片段', '平台资产契约'];

  function snippet() {
    if (!preview) return current?.error
      ? <p role="alert">无法生成观察预览。{draftFields !== undefined ? '请检查草稿字段和合法值。' : current.error}</p>
      : <p role="status">正在读取观察预览…</p>;
    return <>
      {!compact && <div className="snippet-meta">
        <span>编排预览 · 按 Unicode 码点计数 · 正式请求由宿主组装</span>
        <CharacterCount count={preview.snippet.character_count} />
      </div>}
      <pre className="snippet-text">{preview.snippet.text}</pre>
    </>;
  }

  if (compact) return <div className="model-snippet compact">{snippet()}</div>;
  return <section className="model-snippet" aria-label="观察问题预览">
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
        <p><strong>{preview.contract.name}</strong> · <code>{asset_id}@{version}</code></p>
        <p>{preview.contract.observation_definition}</p>
        {preview.contract.description && <p>{preview.contract.description}</p>}
        <ul>{preview.contract.output_fields.map((field) => <ContractField key={field.field_key} field={field} />)}</ul>
        <details><summary>完整字段校验声明</summary>
          <pre className="snippet-text">{JSON.stringify(preview.contract.output_fields, null, 2)}</pre>
        </details>
        {!contractEditor && <details><summary>结构化提示词声明</summary>
          <pre className="snippet-text">{JSON.stringify(preview.contract.structured_prompt, null, 2)}</pre>
        </details>}
      </div>}
      {contractEditor}
    </div>
  </section>;
}
