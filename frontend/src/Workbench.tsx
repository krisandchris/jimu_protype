import { useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { api } from './api/client';
import type { operations } from './api/schema';
import maskExample from './examples/mask.json?raw';

type GateResult = operations['validateRelease']['responses'][200]['content']['application/json'];

function Result({ result }: { result: GateResult }) {
  const snapshot = result.snapshot;
  if (!snapshot) {
    return <ul className="divide-y divide-slate-200 px-5">
      {result.issues.map((issue, index) => <li key={index} className="space-y-1 py-4">
        <div className="break-all font-mono text-xs font-semibold text-amber-800">{issue.code}</div>
        <div className="break-all font-mono text-xs text-slate-500">{issue.path}</div>
        <p className="break-words text-sm">{issue.detail}</p>
      </li>)}
    </ul>;
  }
  const release = snapshot.release;
  return <div className="space-y-5 p-5">
    <dl className="space-y-3 text-sm">
      <div><dt className="text-slate-500">场景</dt><dd className="mt-1 break-all font-mono">{release.scenario_id} @ {release.version}</dd></div>
      <div><dt className="text-slate-500">发布摘要</dt><dd className="mt-1 break-all font-mono text-xs">{release.content_hash}</dd></div>
      <div><dt className="text-slate-500">声明资产</dt><dd>{snapshot.assets.length} 项</dd></div>
    </dl>
    <section className="border-t border-slate-200 pt-4"><h3 className="text-sm font-semibold">发布类别</h3>
      <ul className="mt-2 space-y-2">{release.categories.map(category =>
        <li key={category.category_id} className="break-all font-mono text-xs">{category.category_id}
          <span className="ml-2 font-sans text-slate-500">{release.active_category_ids.includes(category.category_id) ? '已启用' : '未启用'}</span>
        </li>)}</ul>
    </section>
  </div>;
}

export function Workbench() {
  const [source, setSource] = useState(maskExample);
  const [result, setResult] = useState<GateResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [invalid, setInvalid] = useState(false);
  const editor = useRef<HTMLTextAreaElement>(null);

  function edit(value: string) {
    setSource(value);
    setResult(null);
    setMessage('');
    setInvalid(false);
  }

  async function validate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!source.trim()) {
      setInvalid(true);
      editor.current?.focus();
      return;
    }
    setBusy(true);
    setResult(null);
    setMessage('');
    try {
      const reply = await api.POST('/api/v1/releases/validate', { body: { snapshot_json: source } });
      if (reply.data) setResult(reply.data);
      else setMessage(`请求失败（HTTP ${reply.response.status}），请检查服务后重试。`);
    } catch {
      setMessage('未能连接校验服务，请检查连接后重试。');
    } finally {
      setBusy(false);
    }
  }

  return <div className="min-h-screen md:grid md:grid-cols-[220px_minmax(0,1fr)]">
    <aside className="border-b border-slate-200 bg-sidebar md:border-b-0 md:border-r">
      <div className="flex h-16 items-center gap-3 border-b border-slate-200 px-5">
        <span className="logo-grid" aria-hidden="true"><i/><i/><i/><i className="opacity-60"/></span>
        <span className="text-lg font-bold tracking-wide">JIMU <span className="text-sm font-medium tracking-normal text-slate-600">算法工作台</span></span>
      </div>
      <nav aria-label="声明态导航" className="hidden p-3 md:block">
        <p className="px-3 pb-2 pt-4 text-xs font-semibold text-slate-500">声明态</p>
        <a href="#workspace" aria-current="page" className="block rounded-lg bg-brand-100 px-3 py-2.5 text-sm font-semibold text-brand-800">场景发布校验</a>
      </nav>
    </aside>
    <main id="workspace" className="min-w-0">
      <header className="flex h-16 items-center gap-3 border-b border-slate-200 bg-white px-6 text-sm text-slate-500">
        声明态 <span aria-hidden="true">/</span> <span className="text-slate-800">场景发布校验</span>
      </header>
      <div className="mx-auto max-w-[1440px] p-5 lg:p-9">
        <h1 className="text-2xl font-bold tracking-tight">场景发布校验</h1>
        <p className="mb-6 mt-2 text-sm text-slate-600">提交声明快照，核对资产引用、版本与发布完整性。</p>
        <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1.6fr)_minmax(300px,1fr)]">
          <form className="panel" onSubmit={validate}>
            <div className="panel-heading"><label htmlFor="snapshot" className="font-semibold">声明快照</label>
              <button type="button" className="action" disabled={busy} onClick={() => edit(maskExample)}>载入口罩示例</button>
            </div>
            <textarea ref={editor} id="snapshot" spellCheck={false} value={source} readOnly={busy}
              aria-invalid={invalid} aria-describedby={invalid ? 'input-error' : undefined}
              onChange={event => edit(event.target.value)} className="block min-h-80 w-full resize-y bg-slate-50 p-5 font-mono text-xs leading-6 text-slate-800 focus:outline-offset-[-2px] aria-[invalid=true]:ring-2 aria-[invalid=true]:ring-inset aria-[invalid=true]:ring-red-600"
              rows={17} />
            {invalid && <p id="input-error" className="px-5 py-2 text-sm text-red-700">请粘贴声明快照 JSON 或载入示例。</p>}
            <div className="flex items-center justify-between gap-3 border-t border-slate-200 px-5 py-3">
              <span className="font-mono text-xs text-slate-500">JSON · UTF-8</span>
              <button type="submit" disabled={busy} className="rounded-md bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60">{busy ? '校验中…' : '校验快照'}</button>
            </div>
          </form>
          <section className="panel" aria-labelledby="result-heading">
            <div className="panel-heading"><h2 id="result-heading" className="font-semibold">校验结果</h2>
              <span role="status" className="text-sm font-medium text-slate-600">{busy ? '正在校验' : result?.snapshot ? '校验通过' : result ? `${result.issues.length} 个问题` : message ? '请求失败' : '待校验'}</span>
            </div>
            {result ? <Result result={result}/> : <p className="p-5 text-sm text-slate-600">{message || (busy ? '正在检查快照与引用。' : '提交快照后可查看发布摘要或具体问题。')}</p>}
          </section>
        </div>
      </div>
    </main>
  </div>;
}
