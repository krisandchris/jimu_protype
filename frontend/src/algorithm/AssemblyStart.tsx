import { useState } from 'react';
import { Plus, Sparkles } from 'lucide-react';
import { assetRef } from '../api/workbench';
import type { CatalogAsset } from '../api/workbench';
import { condition, fact, mapAst, refKey } from './ast';
import type { Question, Ref, Rule } from './ast';

const examples = [
  ['吊钩下方有人作业', '塔吊吊钩正下方作业区出现人员且正在作业时触发告警，遮挡时输出 unknown。'],
  ['消防通道堆放杂物', '消防通道黄色网格范围内堆放杂物并占用通行区域时触发告警，光线不足时输出 unknown。'],
];

export function AssemblyStart({ requirement, setRequirement, open }: {
  requirement: string;
  setRequirement: (value: string) => void;
  open: (mode: 'agent' | 'manual') => void;
}) {
  return <section className="panel assembly-start" aria-label="新建巡检算法">
    <header><h2>新建巡检算法</h2><p>描述巡检需求发起 Agent 沟通，或手动配置规则。</p></header>
    <div className="assembly-start-grid">
      <div className="assembly-input">
        <label htmlFor="assembly-requirement">巡检需求</label>
        <textarea id="assembly-requirement" rows={3} value={requirement}
          placeholder="描述巡检场景、观察对象、触发条件，以及无法判断时如何处理。"
          onChange={(event) => setRequirement(event.target.value)} />
        <section className="assembly-guide" aria-label="输入内容指南">
          <div><h3>输入内容指南</h3><div className="algorithm-actions">
            {examples.map(([label, example]) => <button key={label} type="button" className="action"
              onClick={() => setRequirement(example)}>{label}</button>)}
          </div></div>
          <ul>
            <li><strong>场景</strong> 写清区域及巡检范围</li>
            <li><strong>观察主体</strong> 指定检测对象</li>
            <li><strong>触发条件</strong> 说明何时告警</li>
            <li><strong>不可判边界</strong> 说明遮挡或模糊时如何处理</li>
          </ul>
        </section>
      </div>
      <div className="assembly-entry">
        <button type="button" className="primary-btn" onClick={() => open('agent')}>
          <Sparkles size={18} aria-hidden="true" /><span><strong>Agent 沟通</strong><small>沟通需求与节点初版</small></span>
        </button>
        <button type="button" className="action" onClick={() => open('manual')}>
          <Plus size={18} aria-hidden="true" /><span><strong>手动创建</strong><small>从空白规则开始</small></span>
        </button>
      </div>
    </div>
  </section>;
}

export function ManualStart({ requirement, catalog, loading, error, onDirty, onContinue, onAgent, subjectRef, questionRef }: {
  requirement: string;
  catalog: CatalogAsset[];
  loading: boolean;
  error: string;
  onDirty: (dirty: boolean) => void;
  onContinue: (rule: Rule) => void;
  onAgent: () => void;
  subjectRef?: Ref;
  questionRef?: Ref;
}) {
  const [name, setName] = useState('');
  const [id, setId] = useState('');
  const [description, setDescription] = useState(requirement);
  const [subjectKey, setSubject] = useState(subjectRef ? refKey(subjectRef) : '');
  const [questionKey, setQuestion] = useState(questionRef ? refKey(questionRef) : '');
  const [field, setField] = useState('');
  const [answer, setAnswer] = useState('');
  const [kind, setKind] = useState<Rule['target_kinds'][number]>('OBJECT');
  const subjects = catalog.filter((asset) => asset.asset_type === 'subject');
  const questions = catalog.filter((asset): asset is Question => asset.asset_type === 'question');
  const subject = subjects.find((asset) => refKey(assetRef(asset)) === subjectKey);
  const question = questions.find((asset) => refKey(assetRef(asset)) === questionKey);
  const fields = question?.output_fields.filter((item) => item.data_type.kind === 'boolean' || item.data_type.kind === 'enum') ?? [];
  const selectedField = fields.find((item) => item.field_key === field)
    ?? (questionRef && questionKey === refKey(questionRef) && fields.length === 1 ? fields[0] : undefined);
  const options = selectedField?.data_type.kind === 'enum' ? selectedField.data_type.values : undefined;
  const expected = answer || options?.[0];
  const ready = !!(subject && question && selectedField && name.trim() && id.trim());

  return <div className="algorithm">
    <header className="panel algorithm-heading"><div><h2>手动创建巡检算法</h2>
      <p>选择精确资产版本并配置首版违规判据。</p></div>
      <button type="button" className="action" onClick={onAgent}>切换为 Agent 沟通</button>
    </header>
    <div className="rule-split">
      <form className="panel rule-forms" onChange={() => onDirty(true)} onSubmit={(event) => {
        event.preventDefault();
        if (!ready || !subject || !question || !selectedField) return;
        const question_ref = assetRef(question);
        const root = condition({
          key: selectedField.field_key, name: selectedField.field_key,
          node: fact(question_ref, selectedField.field_key, true), enumValues: options,
        }, expected);
        onContinue({
          asset_type: 'rule', rule_id: id.trim(), category_id: id.trim(), name: name.trim(),
          version: '1', description, lifecycle_status: 'draft', content_hash: 'sha256:' + '0'.repeat(64),
          applicable_subject_refs: [assetRef(subject)], target_kinds: [kind],
          question_dependencies: [{ question_ref, required: true, target_scope: kind }],
          tool_plan_steps: [], candidate_definition: { when: description }, violation_semantics: { when: description },
          ast_definition: { schema_version: '1.0', root: mapAst(root, (node) => node) },
        });
      }}>
        <section><h2>基础信息</h2><div className="rule-fields">
          <label>规则名称<input required value={name} onChange={(event) => setName(event.target.value)} /></label>
          <label>新算法标识<input required spellCheck={false} autoCapitalize="none" value={id}
            onChange={(event) => setId(event.target.value)} /></label>
          <label className="full-field">违规语义<textarea rows={3} value={description}
            onChange={(event) => setDescription(event.target.value)} /></label>
        </div></section>
        <section><h2>观察主体与问项</h2><div className="rule-fields">
          <label>目标类型<select value={kind} onChange={(event) => setKind(event.target.value === 'OBJECT_GROUP' ? 'OBJECT_GROUP' : 'OBJECT')}>
            <option value="OBJECT">OBJECT</option><option value="OBJECT_GROUP">OBJECT_GROUP</option>
          </select></label>
          <label>观察主体<select required value={subjectKey} onChange={(event) => setSubject(event.target.value)}>
            <option value="">选择主体版本</option>
            {subjects.map((item) => <option key={refKey(assetRef(item))} value={refKey(assetRef(item))}>{item.name} · {item.subject_id}@{item.version}</option>)}
          </select></label>
          <label>观察问项<select required value={questionKey} onChange={(event) => {
            setQuestion(event.target.value); setField(''); setAnswer('');
          }}>
            <option value="">选择问项版本</option>
            {questions.map((item) => <option key={refKey(assetRef(item))} value={refKey(assetRef(item))}>{item.name} · {item.question_id}@{item.version}</option>)}
          </select></label>
          <label>触发字段<select required value={selectedField?.field_key ?? ''} disabled={!fields.length}
            onChange={(event) => { setField(event.target.value); setAnswer(''); }}>
            <option value="">选择布尔或枚举字段</option>
            {fields.map((item) => <option key={item.field_key} value={item.field_key}>{item.field_key}</option>)}
          </select></label>
          {options && <label>触发枚举值<select value={expected} onChange={(event) => setAnswer(event.target.value)}>
            {options.map((item) => <option key={item}>{item}</option>)}
          </select></label>}
        </div></section>
        {loading && <p role="status">正在读取能力目录…</p>}
        {error && <p role="alert">{error}</p>}
        {!loading && !error && (!subjects.length || !questions.length) && <p>能力中心需要至少一个观察主体和问项版本。</p>}
        {question && !fields.length && <p>此问项没有可选的布尔或枚举字段。</p>}
        {!loading && ((subjectKey && !subject) || (questionKey && !question)) && <p role="alert">所选精确能力版本不可解析，请核对能力目录。</p>}
        <div><button className="primary-btn" disabled={!ready}>继续配置判定</button></div>
      </form>
      <section className="panel rule-forms" aria-label="配置预览">
        <h2>配置预览</h2>
        <dl className="assembly-summary">
          <div><dt>判定类别</dt><dd>{id.trim() || '待填写'}</dd></div>
          <div><dt>N03 观察主体</dt><dd>{subject?.name ?? '待选择'}</dd></div>
          <div><dt>N04 观察问项</dt><dd>{question?.name ?? '待选择'}</dd></div>
          <div><dt>规则判定</dt><dd>{selectedField ? <code>{selectedField.field_key} = {expected ?? 'true'}</code> : '待选择触发字段'}</dd></div>
        </dl>
      </section>
    </div>
  </div>;
}
