import { useEffect, useId, useRef, useState } from 'react';
import { LocateFixed, Plus, Trash2 } from 'lucide-react';
import { assetRef, capabilities } from '../api/workbench';
import type { CatalogAsset, Schema } from '../api/workbench';
import { strings } from '../previewFields';
import { refKey } from '../algorithm/ast';

type Subject = Extract<CatalogAsset, { asset_type: 'subject' }>;

export function SubjectGrounding({
  subject,
  draft,
  busy,
  terms,
  errors,
  setTerms,
}: {
  subject: Subject;
  draft: boolean;
  busy: boolean;
  terms: string[];
  errors: Record<number, string>;
  setTerms: (terms: string[]) => void;
}) {
  const id = useId();
  const editor = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!busy && Object.keys(errors).length) {
      editor.current?.querySelector<HTMLInputElement>('input[aria-invalid="true"]')?.focus();
    }
  }, [busy, errors]);
  const [historical, setHistorical] = useState<Schema['HistoricalGrounding'] | null>();
  const [failed, setFailed] = useState(false);
  const [batch, setBatch] = useState('');
  useEffect(() => {
    if (draft || subject.grounding_terms) return;
    const request = new AbortController();
    const exact = assetRef(subject);
    void capabilities.historicalGrounding(exact, request.signal)
      .then((result) => {
        if (result && refKey(result.subject_ref) !== refKey(exact)) throw new Error('定位来源身份不一致');
        if (!request.signal.aborted) setHistorical(result);
      })
      .catch(() => {
        if (!request.signal.aborted) setFailed(true);
      });
    return () => request.abort();
  }, [subject, draft]);

  const savedTerms = subject.grounding_terms ?? historical?.terms;
  const preview = strings(draft ? terms : savedTerms);
  return (
    <section aria-labelledby={id}>
      <h3 id={id}><LocateFixed aria-hidden="true" />定位提示词</h3>
      {draft ? (
        <div className="field-editor subject-term-editor" ref={editor}>
          {!terms.length && <p>当前草稿还未配置定位词。可新增词条，或批量填入经工程来源核实的有序词串。</p>}
          {terms.map((term, index) => (
            <div className="field-form" key={index}>
              <label>
                定位提示词 {index + 1}
                <input
                  value={term}
                  disabled={busy}
                  aria-invalid={Boolean(errors[index])}
                  aria-describedby={errors[index] ? id + '-term-' + index : undefined}
                  onChange={(event) =>
                    setTerms(terms.map((value, i) => i === index ? event.target.value : value))
                  }
                />
              </label>
              <button
                type="button"
                disabled={busy}
                aria-label={`移除定位提示词 ${index + 1}`}
                onClick={() => setTerms(terms.filter((_, i) => i !== index))}
              >
                <Trash2 size={14} aria-hidden="true" />
              </button>
              {errors[index] && (
                <p className="subject-term-error" id={id + '-term-' + index}>
                  {errors[index]}
                </p>
              )}
            </div>
          ))}
          <button type="button" className="soft-btn" disabled={busy} onClick={() => setTerms([...terms, ''])}>
            <Plus aria-hidden="true" />新增定位提示词
          </button>
          <div className="subject-term-batch">
            <label className="edit-label">批量添加定位提示词
              <input value={batch} onChange={(event) => setBatch(event.target.value)}
                placeholder="例如 cargo bike, electric bicycle" disabled={busy} />
            </label>
            <button type="button" className="soft-btn" disabled={busy || !batch.trim()} onClick={() => {
              setTerms([...terms, ...batch.split(',').map((term) => term.trim())]);
              setBatch('');
            }}>添加词条</button>
          </div>
          <p>批量输入用英文逗号分隔，保留短语内部空格。编译时按声明顺序核对工程配置。</p>
        </div>
      ) : savedTerms?.length ? (
        <>
          <ul className="subject-terms">
            {savedTerms.map((term) => <li key={term}>{term}</li>)}
          </ul>
          {historical && (
            <details>
              <summary>技术元数据</summary>
              <p><code>{historical.profile_digest}</code></p>
            </details>
          )}
        </>
      ) : failed ? (
        <p role="alert">历史定位配置读取失败。请维护人核对原部署的签发 Profile 和主体版本引用。</p>
      ) : (
        <p>{savedTerms
          ? '此版本未配置定位词。可点击上方「派生修订」创建草稿并添加词条。'
          : historical === undefined ? '正在读取历史定位配置…'
            : '当前工程未查到此精确版本的历史定位词。请维护人按版本引用核对原部署的签发 Profile。确认词串后，可点击上方「派生修订」在新草稿中录入。'}</p>
      )}
      <details className="preview">
        <summary>N03 模型输入预览</summary>
        <p>{draft ? '草稿声明 · 尚未签发' : '精确版本定位短语 · 按声明顺序'}</p>
        {preview.length ? <ol aria-label="检测短语">{preview.map((term, index) => <li key={index}>{term}</li>)}</ol>
          : <p>当前来源没有可供预览的定位短语。</p>}
        <p>实际短语组合与消息格式由部署的适配器和签发配置决定。</p>
      </details>
    </section>
  );
}
