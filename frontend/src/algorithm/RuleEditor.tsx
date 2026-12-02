import { useEffect, useMemo, useRef, useState } from 'react';
import { Braces, Link2, Save, TriangleAlert, X } from 'lucide-react';
import { assetRef, ruleDrafts } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { ModelSnippetPreview } from '../capabilities/ModelSnippetPreview';
import { readSingleAnswer } from '../capabilities/SingleAnswerQuestion';
import { AstTree, Conditions, AddCondition, FactInput } from './Conditions';
import { ObservationSandbox, Sandbox } from './Sandbox';
import { booleanFields, children, conditionFields, guarded, mapAst, negate, refKey, replaceQuestion, splitGuard } from './ast';
import type { Fact, Node, Question, Rule } from './ast';

const pass = (node: Fact) => node;

function observationColumns(node: Node): string[] {
  if (node.node_type === 'fact_ref') {
    const fact = node.declaration.fact_ref;
    return fact.source === 'observation' ? [fact.question_ref.asset_id + ':' + fact.field_key] : [];
  }
  return children(node).flatMap(observationColumns);
}

export function RuleEditor({ source, rule, versions, questions, dirty, saving, saveError, onEdit, onSave }: {
  source?: Rule; rule: Rule; versions: Rule[]; questions: Question[]; dirty: boolean;
  saving: boolean; saveError: string;
  onEdit: (rule: Rule) => void; onSave: (body: Schema['RuleDraftSave']) => void;
}) {
  const [view, setView] = useState<'business' | 'ast'>('business');
  const [check, setCheck] = useState<{ draft: Schema['RuleDraftInput']; result: Schema['DraftCheck'] }>();
  const [failure, setFailure] = useState<{ draft: Schema['RuleDraftInput']; error: string }>();
  const drawer = useRef<HTMLDialogElement>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const draft = useMemo<Schema['RuleDraftInput']>(() => ({ source_ref: source ? assetRef(source) : null, rule }), [source, rule]);
  const complete = !!rule.version && (!!source || (!!rule.rule_id && !!rule.name.trim()));
  useEffect(() => {
    let active = true;
    if (complete) {
      void ruleDrafts.check(draft).then((result) => {
        if (active) { setCheck({ draft, result }); setFailure(undefined); }
      }).catch((e) => { if (active) setFailure({ draft, error: String(e) }); });
    }
    return () => { active = false; };
  }, [draft, complete]);

  const checked = check?.draft === draft ? check.result : undefined;
  const issues = checked?.errors ?? [];
  const error = failure?.draft === draft ? failure.error : '';
  const collision = !!source && versions.some((r) => r.rule_id === rule.rule_id && r.version === rule.version);
  const ready = !!checked && !issues.length && !error;
  const canSave = dirty && ready && !saving && !collision;
  const root = rule.ast_definition.root;
  const { main, test } = splitGuard(root);
  const boolFields = booleanFields(rule, questions);
  const fields = conditionFields(rule, questions);
  const columns = [...new Set(observationColumns(root))].sort();
  const trialFields = fields.filter((field) => observationColumns(field.node).some((column) => columns.includes(column)));
  const enumTrial = trialFields.some((field) => field.enumValues);
  const paths = new Set(issues.map((i) => i.source_ast_path));
  function edit(next: Partial<Rule>) { onEdit({ ...rule, ...next }); }
  function changeRoot(next: Node) { edit({ ast_definition: { ...rule.ast_definition, root: mapAst(next, pass) } }); }
  function changeMain(next: Node) { changeRoot(test ? guarded(next, test) : next); }

  return <div className="algorithm rule-editor">
    <header className="panel algorithm-heading">
      <div className="min-w-0">
        <span className="algo-badge">草稿</span>
        {source ? <p><code>{source.rule_id}@{source.version}</code> · 将另存为 <strong>{rule.version || '待填写'}</strong></p>
          : <p>首版 v1 · 类别标识随新算法标识生成</p>}
        {saving && <p role="status">保存请求已发出，工作台导航已暂停。关闭或刷新页面后，草稿仍可能写入。</p>}
      </div>
      <div className="algorithm-actions">
        <button className="action" disabled={saving} onClick={() => {
          drawer.current?.showModal();
          setDrawerOpen(true);
        }}><Link2 size={15} /> 精确依赖</button>
        <button className="primary-btn" disabled={!canSave} onClick={() => {
          if (canSave && checked) onSave({ draft, checked_ref: checked.rule_ref });
        }}><Save size={15} /> {saving ? '保存中…' : source ? '保存新修订' : '保存巡检项草稿'}</button>
      </div>
    </header>
    {issues.length > 0 && <section className="algorithm-break" role="alert">
      <h2><TriangleAlert size={16} /> 断链阻断 · 保存已禁用</h2>
      <ul>{issues.map((issue, i) => <li key={i}><code>{issue.source_ast_path}</code> · {issue.message}</li>)}</ul>
    </section>}
    {saveError && <p role="alert" className="algorithm-error">未能确认保存结果，修改仍保留。{saveError}</p>}
    {error && <p role="alert" className="algorithm-error">{error}</p>}
    {collision && <p role="alert" className="algorithm-error">此版本已存在，请填写新的修订版本。</p>}
    <div className="rule-split">
      <section className="panel rule-content">
        <header className="editor-tabs">
          <button aria-pressed={view === 'business'} onClick={() => setView('business')}>业务视图</button>
          <button aria-pressed={view === 'ast'} onClick={() => setView('ast')}><Braces size={14} /> 实时 AST 树</button>
          <span role="status">{ready ? 'AST 校验通过' : issues.length || error ? 'AST 校验未通过' : '待校验'}</span>
        </header>
        <fieldset disabled={saving}>
          {view === 'business' ? <div className="rule-forms">
            <section><h2>基础信息</h2>
              <div className="rule-fields">
                <label>规则名称<input value={rule.name} onChange={(e) => edit({ name: e.target.value })} /></label>
                {source ? <label>目标修订版本<input value={rule.version} onChange={(e) => edit({ version: e.target.value })} /></label>
                  : <label>新算法标识<input spellCheck={false} autoCapitalize="none" value={rule.rule_id}
                    onChange={(e) => edit({ rule_id: e.target.value.trim(), category_id: e.target.value.trim() })} /></label>}
                <label className="full-field">规则描述<textarea rows={2} value={rule.description}
                  onChange={(e) => {
                    const description = e.target.value;
                    edit(source ? { description } : {
                      description, candidate_definition: { when: description }, violation_semantics: { when: description },
                    });
                  }} /></label>
              </div>
            </section>
            <section className="category-binding">
              <h2>类别绑定 <span className="algo-badge">1:1</span></h2>
              <div><span>所属类别</span><code>{rule.category_id}</code></div>
            </section>
            <section className="conditions">
              <h2>违规判定条件</h2>
              <Conditions node={main} fields={fields} update={changeMain} />
              <AddCondition node={main} fields={fields} update={changeMain} />
            </section>
            <section className="unknown-guard">
              <h2><label><input type="checkbox" checked={!!test} disabled={!boolFields.length && !test}
                onChange={(e) => changeRoot(e.target.checked ? guarded(main, negate(boolFields[0].node)) : main)} />
                无法判断保护 <code>unknown_guard</code></label></h2>
              {test && <div className="condition-row"><FactInput node={test} fields={boolFields}
                update={(next) => changeRoot(guarded(main, next))} label="保护字段" /></div>}
            </section>
          </div> : <div className="dot-grid rule-tree"><ul><AstTree node={root} paths={paths} /></ul></div>}
        </fieldset>
      </section>
      {enumTrial ? <ObservationSandbox draft={draft} ready={ready && !saving &&
        rule.question_dependencies.every((dep) => dep.target_scope !== 'GLOBAL') && !rule.tool_plan_steps.length}
        fields={trialFields} />
        : <Sandbox draft={draft} ready={ready && !saving} columns={columns} />}
    </div>
    <dialog ref={drawer} className="panel dependency-drawer" aria-labelledby="dependency-heading"
      onClose={() => setDrawerOpen(false)}>
      <div className="drawer-content">
        <header><div><h2 id="dependency-heading">精确依赖</h2><p>引用锁定资产 ID、版本及内容摘要。</p></div>
          <button className="icon-btn" aria-label="关闭依赖抽屉" onClick={() => drawer.current?.close()}><X size={18} /></button>
        </header>
        <div className="dependency-body">
          <h3>观察问题</h3>
          {rule.question_dependencies.map(({ question_ref: ref, target_scope }) => {
            const options = questions.filter((q) => q.question_id === ref.asset_id);
            return <div key={refKey(ref)} className="dependency-row">
              <strong>{ref.asset_id}</strong>
              <select aria-label={'依赖版本 ' + ref.asset_id} value={refKey(ref)} disabled={saving}
                onChange={(e) => {
                  const after = options.find((q) => refKey(assetRef(q)) === e.target.value);
                  if (after) onEdit(replaceQuestion(rule, ref, assetRef(after)));
                }}>
                {!options.some((q) => refKey(assetRef(q)) === refKey(ref)) &&
                  <option value={refKey(ref)}>{ref.version}（不可解析）</option>}
                {options.map((q) => <option key={refKey(assetRef(q))} value={refKey(assetRef(q))}>
                  v{q.version} · {q.name}
                </option>)}
              </select>
              <label>问项目标范围<select aria-label={'问项目标范围 ' + ref.asset_id} value={target_scope} disabled={saving}
                onChange={(event) => {
                  const scope = event.target.value as typeof target_scope;
                  edit({ question_dependencies: rule.question_dependencies.map((dep) =>
                    refKey(dep.question_ref) === refKey(ref) ? { ...dep, target_scope: scope } : dep) });
                }}>
                {rule.target_kinds.map((kind) => <option key={kind}>{kind}</option>)}
                {rule.target_kinds.length === 2 && <option>BOTH</option>}
                {options.some((question) => refKey(assetRef(question)) === refKey(ref) && readSingleAnswer(question)) &&
                  <option>GLOBAL</option>}
              </select></label>
              {rule.question_dependencies.length > 1 && <button type="button" className="action" disabled={saving}
                onClick={() => edit({ question_dependencies: rule.question_dependencies.filter((dep) => refKey(dep.question_ref) !== refKey(ref)) })}>
                移除问项依赖
              </button>}
              <code>{ref.content_hash}</code>
              {drawerOpen && options.some((q) => refKey(assetRef(q)) === refKey(ref)) &&
                <ModelSnippetPreview exact={ref} compact />}
            </div>;
          })}
          <label>添加精确问项<select value="" disabled={saving} onChange={(event) => {
            const selected = questions.find((item) => refKey(assetRef(item)) === event.target.value);
            if (selected) edit({ question_dependencies: [...rule.question_dependencies, {
              question_ref: assetRef(selected), target_scope: rule.target_kinds[0], required: true,
            }] });
          }}>
            <option value="">选择问项版本</option>
            {questions.filter((item) => !rule.question_dependencies.some((dep) => dep.question_ref.asset_id === item.question_id))
              .map((item) => <option key={refKey(assetRef(item))} value={refKey(assetRef(item))}>{item.name} · v{item.version}</option>)}
          </select></label>
          <h3>观察主体</h3>
          {rule.applicable_subject_refs.map((ref) => <div key={refKey(ref)} className="dependency-row">
            <strong>{ref.asset_id}@{ref.version}</strong><code>{ref.content_hash}</code>
          </div>)}
          {rule.tool_plan_steps.length > 0 && <><h3>工具</h3>{rule.tool_plan_steps.map((step) =>
            <div key={step.step_key} className="dependency-row">
              <strong>{step.step_key} · {step.tool_ref.asset_id}@{step.tool_ref.version}</strong><code>{step.tool_ref.content_hash}</code>
            </div>)}</>}
          {issues.length > 0 && <div className="algorithm-break"><h3>断点</h3>{issues.map((issue, i) =>
            <p key={i}><code>{issue.source_ast_path}</code> · {issue.message}</p>)}</div>}
        </div>
        <footer><button className="action" onClick={() => drawer.current?.close()}>完成</button></footer>
      </div>
    </dialog>
  </div>;
}
