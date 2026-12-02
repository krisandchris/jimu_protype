import { useId, useRef, useState } from 'react';
import {
  Braces,
  Check,
  FileText,
  GitBranch,
  Plus,
  Save,
  Table2,
  Trash2,
  X,
} from 'lucide-react';
import { capabilities, assetRef, GroundingTermsRejected } from '../api/workbench';
import type { CatalogAsset, Schema } from '../api/workbench';
import { AssetVersionRefChip, LifecycleBadge, statuses } from '../components';
import { OutputEditor } from './OutputEditor';
import { QuestionTask } from './QuestionTask';
import { readSingleAnswer, SingleAnswerEditor, singleAnswerError } from './SingleAnswerQuestion';
import { N04InputPreview } from './N04InputPreview';
import { schemaPreview } from '../previewFields';
import { ruleConditionPreview } from '../ruleConditionPreview';
import { expressionPreview } from '../validation/scenePreviewModels';
import { EnumValueChips } from './EnumValueChips';
import { SubjectGrounding } from './SubjectGrounding';
import { identity, pretty } from './model';
import { EvaluationLink } from '../validation/evaluationLinks';
import type { OpenLink } from '../validation/evaluationLinks';

const advance = {
  draft: '提交为候选',
  candidate: '发起评审',
  review: '批准修订',
  approved: '锁定发布',
};
const groundingIssueText: Record<string, string> = {
  grounding_term_empty: '请输入定位提示词。',
  grounding_term_whitespace: '请去掉词项首尾的空白。',
  grounding_term_not_nfc: '此词的字符组合不符合 Unicode NFC，请重新输入。',
  grounding_term_control: '请移除控制字符或不可见的格式字符。',
  grounding_term_reserved: '请移除定位协议的保留标记。',
  grounding_term_duplicate: '此词已在上方填写。',
  string_too_short: '请输入定位提示词。',
  too_short: '请至少保留一个定位提示词。',
};
function errorText(e: unknown) {
  const message = e instanceof Error ? e.message : String(e);
  if (message.includes('asset_in_use')) return '删除或变更已阻止：此版本仍被其他资产或场景引用。';
  if (message.includes('immutable_revision')) return '删除已阻止：资产库保留历史版本。';
  if (message.includes('revision_conflict')) return '该版本号已存在，请使用新的版本号。';
  if (message.includes('breaking_change_requires_review'))
    return '发布已阻止：契约变更影响已发布规则，请在资产库完成影响审查。';
  return message;
}
export function AssetDetail({
  asset,
  updated,
  notify,
  revisions,
  selectRevision,
  open: goTo,
}: {
  asset: CatalogAsset;
  updated: (a: CatalogAsset, old: CatalogAsset) => void;
  notify: (s: string) => void;
  revisions?: CatalogAsset[];
  selectRevision?: (key: string) => void;
  open?: OpenLink;
}) {
  const id = useId(),
    modal = useRef<HTMLDialogElement>(null);
  const ref = assetRef(asset);
  const question = asset.asset_type === 'question' ? asset : null,
    subject = asset.asset_type === 'subject' ? asset : null,
    tool = asset.asset_type === 'tool' ? asset : null;
  const ruleSemantics = asset.asset_type === 'rule' ? ruleConditionPreview(asset.violation_semantics) : undefined;
  const [desc, setDesc] = useState(asset.description),
    [prompt, setPrompt] = useState(pretty(question?.structured_prompt ?? {}));
  const [definition, setDefinition] = useState(question?.observation_definition ?? '');
  const initialObservation = readSingleAnswer(question);
  const [observation, setObservation] = useState(initialObservation);
  const [name, setName] = useState(asset.name);
  const observationChanged = pretty(observation) !== pretty(initialObservation);
  const initialOutputs = pretty(question?.output_fields ?? tool?.output_schema ?? []);
  const [outputs, setOutputs] = useState(initialOutputs);
  const initialInputs = pretty(tool?.input_schema ?? {});
  const [inputs, setInputs] = useState(initialInputs);
  const [terms, setTerms] = useState(subject?.grounding_terms ?? []);
  const [termErrors, setTermErrors] = useState<Record<number, string>>({});
  const termsChanged = pretty(terms) !== pretty(subject?.grounding_terms ?? []);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(''),
    [version, setVersion] = useState('');
  const [operation, setOperation] = useState<'derive' | 'delete'>('derive');
  const draft = asset.lifecycle_status === 'draft' && asset.asset_type !== 'rule';
  const dirty =
    desc !== asset.description ||
    definition !== (question?.observation_definition ?? '') ||
    prompt !== pretty(question?.structured_prompt ?? {}) ||
    outputs !== initialOutputs || inputs !== initialInputs ||
    termsChanged || observationChanged || name !== asset.name;
  const next = advance[asset.lifecycle_status as keyof typeof advance];
  async function act(action: 'derive' | 'delete' | 'save' | 'advance') {
    if (asset.asset_type === 'rule' || busy) return;
    setBusy(true);
    setError('');
    setTermErrors({});
    try {
      if (action === 'delete') {
        await capabilities.remove({ kind: asset.asset_type, ref });
        return;
      }
      let fields: Schema['CapabilityChange']['fields'];
      if (action === 'save') {
        fields = { description: desc };
        if (termsChanged) fields.grounding_terms = terms;
        if (observation) {
          const issue = singleAnswerError(observation);
          if (issue || !name.trim()) { setError(issue || '请输入平台名称。'); return; }
          fields.name = name.trim();
        } else if (question) {
          fields.observation_definition = definition;
          fields.structured_prompt = JSON.parse(prompt);
          fields.output_fields = JSON.parse(outputs);
        }
        if (tool) {
          fields.input_schema = JSON.parse(inputs);
          fields.output_schema = JSON.parse(outputs);
        }
      }
      const result = await capabilities.change({
        action,
        expected: asset,
        fields,
        observation: action === 'save' && observationChanged ? observation : undefined,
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
      if (e instanceof GroundingTermsRejected) {
        const issues: Record<number, string> = {};
        for (const issue of e.issues) {
          const message = groundingIssueText[issue.type] ?? issue.msg;
          const index = issue.loc[3];
          if (typeof index === 'number') issues[index] = message;
          else setError(message);
        }
        setTermErrors(issues);
      } else {
        setError(errorText(e));
      }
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
  return (
    <article className="surface detail" data-kind={asset.asset_type}>
      <div className="detail-top">
        <div className="detail-title">
          <h2>{asset.name}</h2>
          {goTo && (subject || question) && <EvaluationLink open={goTo}
            target={{ page: '算法工作台', assembly: 'manual', ...(subject ? { subject: ref } : { question: ref }) }}>
            用此版本装配算法
          </EvaluationLink>}
          {question && <small className="platform-name">仅平台管理标识</small>}
          {revisions && selectRevision ? <label className="question-version">
            版本
            <select aria-label="观察问题版本" value={identity(asset)} disabled={busy || dirty}
              onChange={(event) => selectRevision(event.target.value)}>
              {revisions.map((revision) => <option key={identity(revision)} value={identity(revision)}>
                {revision.version} · {statuses[revision.lifecycle_status]} · {revision.content_hash.slice(7, 15)}
              </option>)}
            </select>
          </label> : <code className="version-chip">{asset.version}</code>}
          <LifecycleBadge status={asset.lifecycle_status} />
        </div>
        <div className="id-row">
          <AssetVersionRefChip value={ref} kind={asset.asset_type} />
          {asset.asset_type !== 'rule' && (
            <button className="soft-btn" disabled={busy || dirty} onClick={() => open('derive')}>
              <GitBranch />
              派生修订
            </button>
          )}
        </div>
      </div>
      <div className="detail-body">
        {question && observation ? (
          <section className="observation-task" aria-label="观察任务">
            <h3>观察任务</h3>
            {draft ? <>
              <SingleAnswerEditor value={observation} change={setObservation} />
              <details><summary>编辑平台信息</summary>
                <label className="edit-label">平台名称<input name="name" required value={name} onChange={(event) => setName(event.target.value)} /></label>
                <label className="edit-label">平台描述<textarea name="description" rows={2} value={desc} onChange={(event) => setDesc(event.target.value)} /></label>
              </details>
            </> : <div className="observation-card">
              <h4>视觉目标</h4><p>{observation.target}</p>
              <h4>作者声明的答案枚举</h4><EnumValueChips values={observation.output} />
            </div>}
            <N04InputPreview exact={ref} draft={draft} observation={draft && observationChanged ? observation : undefined} />
          </section>
        ) : question ? (
          <><N04InputPreview exact={ref} legacy draft={draft} legacyDraft={draft ? {
            draftFields: outputs !== initialOutputs ? outputs : undefined,
            draftPrompt: prompt !== pretty(question.structured_prompt) ? prompt : undefined,
            draftDefinition: definition,
          } : undefined} /><QuestionTask
            question={question}
            draft={draft}
            description={desc}
            setDescription={setDesc}
            definition={definition}
            setDefinition={setDefinition}
            prompt={prompt}
            setPrompt={setPrompt}
            outputs={outputs}
            setOutputs={setOutputs}
            outputsChanged={outputs !== initialOutputs}
            promptChanged={prompt !== pretty(question.structured_prompt)}
          /></>
        ) : (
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
            {subject && (
              <p>
                主体类型 <code>{subject.subject_type}</code>
              </p>
            )}
          </section>
        )}
        {subject && (
          <SubjectGrounding
            subject={subject}
            draft={draft}
            busy={busy}
            terms={terms}
            errors={termErrors}
            setTerms={(value) => {
              setTerms(value);
              setTermErrors({});
              setError('');
            }}
          />
        )}
        {tool && (
          <><section aria-label="N05 工具声明">
            <h3>N05 工具声明</h3>
            <dl className="tool-runtime">
              <div><dt>支持作用域</dt><dd>{tool.supported_scopes.join(' / ')}</dd></div>
            </dl>
            <p>运行参数（执行模式、超时）未接入能力中心。请查阅对应部署的工具绑定、编译计划和执行记录。</p>
          </section><section aria-label="输入契约">
            <h3><Braces />输入契约</h3>
            {draft ? <label className="edit-label">输入 Schema JSON
              <textarea className="code-edit" rows={5} disabled={busy}
                value={inputs} onChange={(event) => setInputs(event.target.value)} />
            </label> : null}
            <ToolInputPreview schema={tool.input_schema} working={draft ? inputs : undefined} />
          </section><section>
            <h3>
              <Table2 />
              输出契约<span className="count">{tool.output_schema.length}</span>
            </h3>
            {draft ? (
              <OutputEditor text={outputs} write={setOutputs} tool />
            ) : (
              <table className="fields-table">
                <thead>
                  <tr>
                    <th scope="col">字段标识</th>
                    <th scope="col">类型</th>
                    <th scope="col">字段说明</th>
                  </tr>
                </thead>
                <tbody>
                  {tool.output_schema.map((f) => (
                    <tr key={f.fact_key}>
                      <td>
                        <code>{f.fact_key}</code>
                      </td>
                      <td>
                        <span>{f.data_type.kind}</span>
                      </td>
                      <td>{f.description || f.fact_key}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section><section>
            <details className="preview"><summary>技术元数据</summary>
              <pre className="snippet-text">{tool.implementation_ref}@{tool.implementation_version}</pre>
            </details>
          </section></>
        )}
        {asset.asset_type === 'rule' && (
          <section>
            <h3>
              <Braces />
              判定条件
            </h3>
            <details className="preview"><summary>N06 判定表达式预览</summary>
              <p>来源 · 此规则版本的违规语义</p>
              {ruleSemantics
                ? <pre className="snippet-text" aria-label="规则业务语义">{JSON.stringify(ruleSemantics, null, 2)}</pre>
                : <p>此版本未提供可预览的违规语义。</p>}
              <pre>{expressionPreview(asset.ast_definition.root)}</pre>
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
          {asset.lifecycle_status === 'published' ? (
            <details className="version-actions">
              <summary>更多版本操作</summary>
              <button type="button" disabled={busy} className="delete-btn" onClick={() => open('delete')}>
                <Trash2 />删除版本
              </button>
            </details>
          ) : <button disabled={busy} className="delete-btn" onClick={() => open('delete')}>
            <Trash2 />
            删除版本
          </button>}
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

function ToolInputPreview({ schema, working }: { schema: unknown; working?: string }) {
  let content: unknown = schema;
  if (working !== undefined) {
    try { content = JSON.parse(working); } catch { content = undefined; }
  }
  return <details className="preview">
    <summary>N05 工具入参预览</summary>
    <p>{working !== undefined ? '工作副本 · 声明允许的入参。' : '精确版本 · 声明允许的入参。'}实际参数模板由场景编译提供。</p>
    {content === undefined ? <p>工具入参格式无法读取。</p>
      : <pre className="snippet-text">{JSON.stringify(schemaPreview(content), null, 2)}</pre>}
  </details>;
}
