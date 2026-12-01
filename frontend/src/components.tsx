import { useEffect, useId, useRef, useState } from 'react';
import { Check, CheckCircle2, Copy, Fingerprint, Link2, Search, X } from 'lucide-react';
import type { CatalogAsset, Schema } from './api/workbench';

export const statuses = {
  draft: '草稿',
  candidate: '候选',
  review: '评审中',
  approved: '已批准',
  published: '已发布',
  deprecated: '已弃用',
  archived: '已归档',
};
export function LifecycleBadge({ status }: { status: CatalogAsset['lifecycle_status'] }) {
  return (
    <span className={'life life-' + status}>
      <i />
      {statuses[status]}
    </span>
  );
}
export function SegmentedControl<T extends string>({
  label,
  options,
  value,
  select,
}: {
  label: string;
  options: ReadonlyArray<{ value: T; label: string }>;
  value: T;
  select: (v: T) => void;
}) {
  return (
    <div className="segments" role="group" aria-label={label}>
      {options.map((o) => (
        <button
          type="button"
          key={o.value}
          aria-pressed={o.value === value}
          onClick={() => select(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
export function ListSearch({ label, value, onChange }: {
  label: string; value: string; onChange: (value: string) => void;
}) {
  return <label className="search list-search">
    <Search aria-hidden="true" />
    <input type="search" aria-label={label} placeholder="搜索名称或标识"
      value={value} onChange={(event) => onChange(event.target.value)} />
  </label>;
}

export function matchesSearch(query: string, ...values: string[]) {
  const term = query.trim().toLocaleLowerCase();
  return !term || values.some((value) => value.toLocaleLowerCase().includes(term));
}

export function AssetVersionRefChip({
  value,
  kind,
}: {
  value: Schema['AssetVersionRef'];
  kind: NonNullable<Schema['SnapshotIssue']['asset_type']> | 'dataset'
    | 'adapter' | 'implementation' | 'renderer' | 'model_binding';
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const [message, setMessage] = useState('');
  async function copy() {
    try {
      await navigator.clipboard.writeText(JSON.stringify(value, null, 2));
      setMessage('已复制完整版本引用');
    } catch {
      setMessage('剪贴板不可用，请选择下方内容手动复制');
    }
  }
  return (
    <>
      <button
        type="button"
        className="ref-chip"
        aria-label={'核对版本引用 ' + value.asset_id}
        onClick={() => {
          setMessage('');
          dialog.current?.showModal();
        }}
      >
        <Link2 size={13} />
        {value.asset_id}@{value.version}
      </button>
      <dialog ref={dialog} aria-labelledby={title} className="ref-dialog exact-ref">
        <div className="dialog-head">
          <Fingerprint />
          <h2 id={title}>精确版本引用</h2>
          <button type="button" autoFocus aria-label="关闭版本核对" onClick={() => dialog.current?.close()}>
            <X size={18} />
          </button>
        </div>
        <dl>
          <div>
            <dt>类型</dt>
            <dd>{kind}</dd>
          </div>
          <div>
            <dt>标识</dt>
            <dd>{value.asset_id}</dd>
          </div>
          <div>
            <dt>版本</dt>
            <dd>{value.version}</dd>
          </div>
          <div className="ref-digest">
            <dt>完整 sha256 摘要</dt>
            <dd>{value.content_hash}</dd>
          </div>
        </dl>
        <div className="dialog-foot">
          <button type="button" className="primary-btn" onClick={() => void copy()}>
            {message.startsWith('已复制') ? <Check /> : <Copy />}复制引用
          </button>
          <button type="button" className="soft-btn" onClick={() => dialog.current?.close()}>关闭</button>
          <span role="status">{message}</span>
        </div>
      </dialog>
    </>
  );
}
export function Toast({ text, clear }: { text: string; clear: () => void }) {
  useEffect(() => {
    if (text) {
      const id = setTimeout(clear, 4400);
      return () => clearTimeout(id);
    }
  }, [text, clear]);
  return (
    <div role="status" className={text ? 'toast' : ''}>
      {text && (
        <>
          <CheckCircle2 size={18} />
          {text}
          <button onClick={clear} aria-label="关闭通知">
            <X size={15} />
          </button>
        </>
      )}
    </div>
  );
}
