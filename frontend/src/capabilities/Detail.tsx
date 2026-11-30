import { useId, useRef, useState } from 'react';
import {
  Braces,
  Check,
  Code2,
  FileText,
  GitBranch,
  LockKeyhole,
  Plus,
  Save,
  Table2,
  Trash2,
  X,
} from 'lucide-react';
import { capabilities, assetRef } from '../api/workbench';
import type { CatalogAsset, Schema } from '../api/workbench';
import { AssetVersionRefChip, LifecycleBadge } from '../components';
import { OutputEditor } from './OutputEditor';
import { kinds, pretty } from './model';

const advance = {
  draft: '提交为候选',
  candidate: '发起评审',
  review: '批准修订',
  approved: '锁定发布',
};
function errorText(e: unknown) {
  const message = e instanceof Error ? e.message : String(e);
  if (message.includes('asset_in_use')) return '删除或变更已阻止：此版本仍被其他资产或场景引用。';
  if (message.includes('immutable_revision')) return '删除已阻止：资产库保留历史版本。';
  if (message.includes('revision_conflict')) return '该版本号已存在，请使用新的版本号。';
  if (message.includes('breaking_change_requires_review'))
    return '发布已阻止：输出变更影响已发布规则，请在资产库完成影响审查。';
  return message;
}
export function AssetDetail({
  asset,
  updated,
  notify,
}: {
  asset: CatalogAsset;
  updated: (a: CatalogAsset, old: CatalogAsset) => void;
  notify: (s: string) => void;
}) {
  const id = useId(),
    modal = useRef<HTMLDialogElement>(null);
  const meta = kinds[asset.asset_type],
    ref = assetRef(asset);
  const question = asset.asset_type === 'question' ? asset : null,
    tool = asset.asset_type === 'tool' ? asset : null;
  const [desc, setDesc] = useState(asset.description),
    [prompt, setPrompt] = useState(pretty(question?.structured_prompt ?? {}));
  const initialOutputs = pretty(question?.output_fields ?? tool?.output_schema ?? []);
  const [outputs, setOutputs] = useState(initialOutputs);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(''),
    [version, setVersion] = useState('');
  const [operation, setOperation] = useState<'derive' | 'delete'>('derive');
  const draft = asset.lifecycle_status === 'draft' && asset.asset_type !== 'rule';
  const dirty =
    desc !== asset.description ||
    prompt !== pretty(question?.structured_prompt ?? {}) ||
    outputs !== initialOutputs;
  const next = advance[asset.lifecycle_status as keyof typeof advance];
  async function act(action: 'derive' | 'delete' | 'save' | 'advance') {
    if (asset.asset_type === 'rule' || busy) return;
    setBusy(true);
    setError('');
    try {
      if (action === 'delete') {
        await capabilities.remove({ kind: asset.asset_type, ref });
        return;
      }
      let fields: Schema['CapabilityChange']['fields'];
      if (action === 'save') {
        fields = { description: desc };
        if (question) {
          fields.structured_prompt = JSON.parse(prompt);
          fields.output_fields = JSON.parse(outputs);
        }
        if (tool) fields.output_schema = JSON.parse(outputs);
      }
      const result = await capabilities.change({
        action,
        expected: asset,
        fields,
        version: action === 'derive' ? version.trim() : undefined,
      });
      modal.current?.close();
      updated(result, asset);
      notify(
        action === 'derive'
          ? '已派生草稿 v' + result.version
          : action === 'save'
            ? '草稿已保存'
            : '生命周期已更新',
      );
    } catch (e) {
      setError(errorText(e));
      modal.current?.close();
    } finally {
      setBusy(false);
    }
  }
  function open(op: 'derive' | 'delete') {
    setError('');
    setOperation(op);
    setVersion('');
    modal.current?.showModal();
  }
  const fieldRows =
    question?.output_fields.map((f) => ({
      key: f.field_key,
      name: f.name,
      type: f.data_type.kind,
      info: f.description,
    })) ??
    tool?.output_schema.map((f) => ({
      key: f.fact_key,
      name: f.fact_key,
      type: f.data_type.kind,
      info: f.description,
    }));
  return (
    <article className="surface detail" data-kind={asset.asset_type}>
      <div className="detail-top">
        <div className="detail-title">
          <span className="kind-icon">
            <meta.icon />
          </span>
          <div>
            <span className="over-type">
              {meta.label} / {meta.name}
            </span>
            <h2>{asset.name}</h2>
          </div>
          <LifecycleBadge status={asset.lifecycle_status} />
        </div>
        <div className="id-row">
          <AssetVersionRefChip value={ref} />
          {asset.asset_type !== 'rule' && (
            <button className="soft-btn" disabled={busy || dirty} onClick={() => open('derive')}>
              <GitBranch />
              派生修订
            </button>
          )}
        </div>
      </div>
      <div className="detail-body">
        <section>
          <h3>
            <FileText />
            能力定义
          </h3>
          {draft ? (
            <label className="edit-label">
              描述
              <textarea value={desc} onChange={(e) => setDesc(e.target.value)} />
            </label>
          ) : (
            <p>{asset.description}</p>
          )}
          {question && <p>{question.observation_definition}</p>}
          {asset.asset_type === 'subject' && (
            <p>
              主体类型 <code>{asset.subject_type}</code>
            </p>
          )}
          {tool && (
            <p>
              作用域 {tool.supported_scopes.join(' / ')} · {tool.implementation_ref}@
              {tool.implementation_version}
            </p>
          )}
        </section>
        {question && (
          <section>
            <h3>
              <Braces />
              结构化提示词<small>structured_prompt</small>
            </h3>
            {draft ? (
              <textarea
                aria-label="结构化提示词 JSON"
                className="code-edit"
                rows={5}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
              />
            ) : (
              <div className="codebox">
                <div>
                  <Code2 size={13} />
                  JSON
                  <LockKeyhole size={12} />
                </div>
                <pre>{pretty(question.structured_prompt)}</pre>
              </div>
            )}
          </section>
        )}
        {fieldRows && (
          <section>
            <h3>
              <Table2 />
              输出字段<span className="count">{fieldRows.length}</span>
            </h3>
            {draft ? (
              <OutputEditor text={outputs} write={setOutputs} tool={!!tool} />
            ) : (
              <table className="fields-table">
                <thead>
                  <tr>
                    <th>字段标识</th>
                    <th>类型</th>
                    <th>字段说明</th>
                  </tr>
                </thead>
                <tbody>
                  {fieldRows.map((f) => (
                    <tr key={f.key}>
                      <td>
                        <code>{f.key}</code>
                      </td>
                      <td>
                        <span>{f.type}</span>
                      </td>
                      <td>{f.info || f.name}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
        )}
        {asset.asset_type === 'rule' && (
          <section>
            <h3>
              <Braces />
              判定条件
            </h3>
            <pre className="code-edit">{pretty(asset.violation_semantics)}</pre>
            <details>
              <summary>查看完整规则 AST</summary>
              <pre>{pretty(asset.ast_definition)}</pre>
            </details>
          </section>
        )}
        {error && (
          <p className="problem" role="alert">
            {error}
          </p>
        )}
      </div>
      {asset.asset_type !== 'rule' && (
        <footer className="detail-actions">
          <button disabled={busy} className="delete-btn" onClick={() => open('delete')}>
            <Trash2 />
            删除版本
          </button>
          <div>
            {draft && (
              <button
                className="soft-btn"
                disabled={!dirty || busy}
                onClick={() => void act('save')}
              >
                <Save />
                保存草稿
              </button>
            )}
            {next && (
              <button
                className="primary-btn"
                disabled={busy || dirty}
                onClick={() => void act('advance')}
              >
                <Check />
                {next}
              </button>
            )}
          </div>
        </footer>
      )}
      <dialog ref={modal} aria-labelledby={id} className="ref-dialog">
        <div className="dialog-head">
          <h2 id={id}>{operation === 'derive' ? '派生修订' : '删除版本'}</h2>
          <form method="dialog">
            <button aria-label="关闭">
              <X size={18} />
            </button>
          </form>
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void act(operation);
          }}
        >
          <p>
            {operation === 'derive'
              ? '从当前版本复制一份可编辑草稿。'
              : '资产库会检查引用关系及历史保留策略。'}
          </p>
          <code>
            {ref.asset_id}@{ref.version}
          </code>
          {operation === 'derive' && (
            <label className="edit-label">
              新版本号
              <input required value={version} onChange={(e) => setVersion(e.target.value)} />
            </label>
          )}
          <div className="dialog-foot">
            <button type="button" className="soft-btn" onClick={() => modal.current?.close()}>
              取消
            </button>
            <button
              className="primary-btn"
              disabled={busy || (operation === 'derive' && !version.trim())}
            >
              {operation === 'derive' ? <Plus /> : <Trash2 />}
              {operation === 'derive' ? '创建草稿' : '确认删除'}
            </button>
          </div>
        </form>
      </dialog>
    </article>
  );
}
