import { useId, useRef, useState } from 'react';
import { assetRef, ruleDrafts } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { refKey } from './ast';
import type { Rule } from './ast';

export function RuleRelease({ rule, signed }: { rule: Rule; signed: (value: Rule) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const pending = useRef(false);
  const title = useId();
  const [plan, setPlan] = useState<Schema['RuleDependencyPromotion'][]>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const ref = assetRef(rule);

  async function start() {
    setPlan(undefined);
    setError('');
    dialog.current?.showModal();
    try { setPlan(await ruleDrafts.releasePlan(ref)); }
    catch (reason) { setError(String(reason)); }
  }
  async function confirm() {
    if (!plan || pending.current) return;
    pending.current = true;
    setBusy(true);
    setError('');
    try {
      const value = await ruleDrafts.release({
        ref, confirmed_promotions: plan.map(({ kind, ref }) => ({ kind, ref })),
      });
      if (value.lifecycle_status !== 'published' || refKey(assetRef(value)) !== refKey(ref))
        throw new Error('签版回执与已确认的版本不一致。');
      dialog.current?.close();
      signed(value);
    } catch (reason) { setError(String(reason)); }
    finally { pending.current = false; setBusy(false); }
  }
  return <>
    <button type="button" className="primary-btn" onClick={() => void start()}>签版算法</button>
    <dialog className="panel leave-dialog" ref={dialog} aria-labelledby={title}
      onCancel={(event) => { if (pending.current) event.preventDefault(); }}>
      <h1 id={title}>确认签发算法版本</h1>
      <p>{rule.name} · v{rule.version}。签版后可发起离线评测，场景准入仍需通过评测门禁。</p>
      {!plan && !error && <p role="status">正在核对精确依赖…</p>}
      {plan && (plan.length ? <>
        <p>随规则签版晋级的能力版本</p>
        <ul>{plan.map(({ kind, ref, name, lifecycle_status }) => <li key={kind + refKey(ref)}>
          <strong>{name} · v{ref.version}</strong> <span>({lifecycle_status})</span>
          <details><summary>技术元数据</summary><code>{ref.asset_id} · {ref.content_hash}</code></details>
        </li>)}</ul>
      </> : <p>精确依赖均已发布。</p>)}
      {error && <p role="alert">{error}</p>}
      <div className="algorithm-actions">
        <button type="button" className="action" autoFocus disabled={busy} onClick={() => dialog.current?.close()}>取消</button>
        <button type="button" className="action" disabled={!plan || busy} onClick={() => void confirm()}>
          {busy ? '签发中…' : '确认签版及能力晋级'}
        </button>
      </div>
    </dialog>
  </>;
}
