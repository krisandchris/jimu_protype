import { useEffect, useId, useRef, useState } from 'react';
import { LocateFixed, Plus, Trash2 } from 'lucide-react';
import { assetRef, capabilities } from '../api/workbench';
import type { CatalogAsset, Schema } from '../api/workbench';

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
  useEffect(() => {
    if (draft || subject.grounding_terms) return;
    const request = new AbortController();
    void capabilities.historicalGrounding(assetRef(subject), request.signal)
      .then((result) => {
        if (!request.signal.aborted) setHistorical(result);
      })
      .catch(() => {
        if (!request.signal.aborted) setFailed(true);
      });
    return () => request.abort();
  }, [subject, draft]);

  const savedTerms = subject.grounding_terms ?? historical?.terms;
  return (
    <section aria-labelledby={id}>
      <h3 id={id}><LocateFixed aria-hidden="true" />定位提示词</h3>
      {draft ? (
        <div className="field-editor subject-term-editor" ref={editor}>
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
          <p>按原生词填写。编译时与该主体版本的工程定位配置逐项核对。</p>
        </div>
      ) : savedTerms ? (
        <>
          <ul className="subject-terms">
            {savedTerms.map((term) => <li key={term}>{term}</li>)}
          </ul>
          {historical && (
            <details>
              <summary>查看历史工程配置来源</summary>
              <p><code>{historical.profile_digest}</code></p>
            </details>
          )}
        </>
      ) : failed ? (
        <p role="alert">历史定位配置读取失败。</p>
      ) : (
        <p>{historical === undefined ? '正在读取历史定位配置…' : '此版本暂无可查的定位词。'}</p>
      )}
    </section>
  );
}
