import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { ArrowRight, CheckCircle2, Plus, Rocket, X } from 'lucide-react';
import { assetRef, capabilities, evaluations, isAvailableReport, scenes, ScenePublishRejected } from '../api/workbench';
import type { CatalogAsset, Schema } from '../api/workbench';
import type { Crumb } from '../TopBar';
import { ObservationHostNotice, PromptDiagnostics } from '../capabilities/ObservationHostNotice';
import { AssetVersionRefChip, LifecycleBadge, ListSearch, matchesSearch } from '../components';
import { GateResult } from '../GateResult';
import { refKey } from '../algorithm/ast';
import type { WorkbenchLink } from '../inspection/common';
import { EvaluationLink, evaluationTarget } from './evaluationLinks';
import type { OpenLink } from './evaluationLinks';

type Ref = Schema['AssetVersionRef'];
type Entry = Schema['SceneListItem'];
type Snapshot = Schema['DeclarativeSnapshot'];
type Member = Snapshot['assets'][number];
type Selection = Schema['SceneSelection'];
type Rule = Extract<CatalogAsset, { asset_type: 'rule' }>;
type PublishRejection = {
  ref: Ref;
  source: string;
  detail: Exclude<Schema['ScenePublishConflict']['detail'], { kind: 'gate_rejected' }>;
};
type CheckedCandidate = { source: string; gate: Schema['ReleaseGate'] };
type Step = 1 | 2 | 3 | 4;
const steps: Record<Step, string> = { 1: '选入规则与版本', 2: '清单摘要', 3: '双门禁校验', 4: '锁定快照' };
const kinds: Record<Member['asset_type'], string> = {
  subject: '主体', question: '问项', tool: '工具', rule: '规则',
  ranking_policy: '排序策略', mapping_policy: '映射策略',
  prompt_master: '提示词主声明', shared_component: '共享组件',
};

function name(release: Entry['release']) {
  return typeof release.metadata?.name === 'string' ? release.metadata.name : release.scenario_id;
}

function JointObservation({ preview }: { preview: Schema['SceneObservationPreview'] }) {
  return <details className="joint-observation preview">
    <summary>N04 观察判据编排预览</summary>
    <ObservationHostNotice />
    <p className="snippet-meta">
      <span>编译目录全集 · {preview.question_groups.length} 个问项</span>
      <strong>{preview.character_count} 字</strong>
    </p>
    <p>全局指令、题级指引、字段行及分隔换行按 Unicode 码点计数。</p>
    <details>
      <summary>全局指令 · System（预览角色）</summary>
      <pre className="snippet-text">{preview.system_prompt}</pre>
    </details>
    <div aria-label="多题合并平铺">
      {preview.question_groups.map((group) => <div className="joint-question" key={group.question_index}>
        <PromptDiagnostics items={group.diagnostics} />
        {group.guidance.length > 0 && <div className="observation-guidance">
          <strong>题级执行指引</strong>
          <pre className="snippet-text" data-preview-text>{group.guidance.join('\n')}</pre>
        </div>}
        <ol start={group.first_line + 1} aria-label="逻辑字段行与精确版本">
          {preview.lines.slice(group.first_line, group.first_line + group.line_count).map((line, offset) => (
            <li className="joint-field" key={line.field_key}>
              <pre className="snippet-text" data-preview-text>{line.text}</pre>
              <div className="joint-field-owner">
                <span>字段行 {group.first_line + offset + 1}</span>
                <AssetVersionRefChip value={group.question_ref} kind="question" />
              </div>
            </li>
          ))}
        </ol>
      </div>)}
    </div>
  </details>;
}

function memberRef(asset: Member): Ref {
  if (asset.asset_type === 'subject' || asset.asset_type === 'question' || asset.asset_type === 'rule' || asset.asset_type === 'tool') return assetRef(asset);
  const asset_id = asset.asset_type === 'prompt_master' ? asset.master_id
    : asset.asset_type === 'shared_component' ? asset.component_id : asset.policy_id;
  return { asset_id, version: asset.version, content_hash: asset.content_hash };
}

function blocksPublish(rejection: PublishRejection, selection: Selection, checked?: CheckedCandidate) {
  if (rejection.detail.kind === 'library_conflict') {
    return rejection.ref.version === selection.version;
  }
  const snapshot = checked?.gate.structural.snapshot;
  if (!checked?.gate.ready || !snapshot || rejection.source === checked.source) return true;
  const owners = [
    ...snapshot.assets.map((asset) => ({ kind: asset.asset_type, ref: memberRef(asset) })),
    { kind: 'scenario', ref: {
      asset_id: snapshot.release.scenario_id,
      version: snapshot.release.version,
      content_hash: snapshot.release.content_hash,
    } },
  ];
  return rejection.detail.issues.some((issue) => {
    // A newly admitted candidate must drop the offending exact lock, not just change unrelated fields.
    const target = issue.reference;
    if (target) return owners.some(({ ref }) => refKey(ref) === refKey(target));
    if (!issue.asset_type || !issue.asset_id || !issue.version) return true;
    return owners.some(({ kind, ref }) => kind === issue.asset_type && ref.asset_id === issue.asset_id
      && (kind === 'scenario' || ref.version === issue.version));
  });
}

function RejectionNotice({ rejection }: { rejection: PublishRejection }) {
  const { detail, ref } = rejection;
  return (
    <section role="alert" className="validation-gate failed validation-stack">
      <h3>签发拒绝 · <code>{detail.kind}</code></h3>
      <p><code>{ref.asset_id}@{ref.version}</code> · <code className="validation-digest">{ref.content_hash}</code></p>
      {detail.kind === 'library_conflict' ? (
        <p><code>{detail.code}</code>{detail.code === 'revision_conflict' && ' · 此版本已被占用。请在第 1 步改用可用版本并重新核证。'}</p>
      ) : (
        <>
          <p>事务复核发现引用问题。请重新选取合格的精确资产并核证。</p>
          <ul className="validation-checks">
            {detail.issues.map((issue, index) => (
              <li key={index}>
                <code>{issue.code}</code> · <code>{issue.path}</code> · {issue.detail}
                {issue.asset_id && <p>受影响资产 <code>{issue.asset_id}@{issue.version}</code></p>}
                {issue.reference && <p>精确引用 <code>{issue.reference.asset_id}@{issue.reference.version}</code> · <code className="validation-digest">{issue.reference.content_hash}</code></p>}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function AssetList({ snapshot, omitted, toggle }: {
  snapshot: Snapshot;
  omitted?: Ref[];
  toggle?: (ref: Ref) => void;
}) {
  const active = new Set(snapshot.release.active_category_ids);
  const categories = new Map(snapshot.release.categories.map((row) => [refKey(row.rule_ref), row.category_id]));
  return (
    <div className="validation-table" role="region" aria-label="快照资产清单" tabIndex={0}>
      <table>
        <thead>
          <tr><th scope="col">资产</th><th scope="col">精确版本引用</th><th scope="col">状态</th>{toggle && <th scope="col">操作</th>}</tr>
        </thead>
        <tbody>
          {snapshot.assets.map((asset) => {
            const ref = memberRef(asset);
            const category = categories.get(refKey(ref));
            const out = omitted?.some((row) => refKey(row) === refKey(ref));
            return (
              <tr key={asset.asset_type + refKey(ref)}>
                <th scope="row">
                  {('name' in asset && asset.name) || ref.asset_id}
                  <small>{kinds[asset.asset_type]}{category && ` · ${category} · ${active.has(category) ? '启用' : '停用'}`}</small>
                </th>
                <td><AssetVersionRefChip kind={asset.asset_type} value={ref} /></td>
                <td>{out ? <span className="validation-tag failed">未纳入包</span> : <LifecycleBadge status={asset.lifecycle_status} />}</td>
                {toggle && <td>{asset.asset_type === 'question' &&
                  <label className="validation-nowrap"><input type="checkbox" checked={!out} onChange={() => toggle(ref)} /> 随包纳入</label>
                }</td>}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Wizard({ selection, setSelection, rules, publishScene, rejections, changeVersion }: {
  selection: Selection;
  setSelection: (selection: Selection) => void;
  rules: Rule[];
  publishScene: (source: string, expected: Ref, reports?: Schema['ReportSelection'][]) => Promise<void>;
  rejections: PublishRejection[];
  changeVersion: (version: string) => Promise<void>;
}) {
  const [step, setStep] = useState<Step>(1);
  const [candidate, setCandidate] = useState<Schema['SceneCandidate']>();
  const [checked, setChecked] = useState<CheckedCandidate>();
  const [availableReports, setAvailableReports] = useState<Schema['StoredEvaluation'][]>([]);
  const [reportChoices, setReportChoices] = useState<Record<string, Ref>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const focus = useRef<HTMLHeadingElement>(null);
  const active = selection.active_category_ids;
  const blockers = rejections.filter((rejection) => blocksPublish(rejection, selection, checked));
  const verifiedRelease = checked?.gate.structural.snapshot?.release;
  const canLock = checked?.gate.ready === true && blockers.length === 0
    && verifiedRelease?.scenario_id === selection.scenario_id && verifiedRelease.version === selection.version;
  const versionConflict = blockers.some(({ detail }) => detail.kind === 'library_conflict' && detail.code === 'revision_conflict');
  const byCategory = new Map<string, Rule[]>();
  for (const rule of rules) {
    const options = byCategory.get(rule.category_id) ?? [];
    options.push(rule);
    byCategory.set(rule.category_id, options);
  }
  const categoryIds = [...byCategory.keys()].sort();
  const ruleRefs = [...new Map(selection.categories.map(({ rule_ref }) => [refKey(rule_ref), rule_ref])).values()];
  const needsReport = ruleRefs.some((ref) => availableReports.some(({ snapshot }) => refKey(snapshot.report.selection.target_ref) === refKey(ref)))
    || !!checked?.gate.evaluation_issues?.length;

  useEffect(() => { focus.current?.focus(); }, [step]);

  function edit(next: Selection) {
    setSelection(next);
    setChecked(undefined);
    setError('');
  }

  function choose(category_id: string, rule?: Rule) {
    const remaining = selection.categories.filter((row) => row.category_id !== category_id);
    const nextActive = active.filter((item) => item !== category_id);
    const wasIncluded = remaining.length !== selection.categories.length;
    edit({
      ...selection,
      categories: rule ? [...remaining, { category_id, rule_ref: assetRef(rule) }] : remaining,
      active_category_ids: rule && (active.includes(category_id) || !wasIncluded) ? [...nextActive, category_id] : nextActive,
    });
    setCandidate(undefined);
  }

  async function run(task: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError('');
    try { await task(); }
    catch (err) { setError(String(err)); }
    finally { setBusy(false); }
  }

  async function go(next: Step) {
    if (busy || next === step) return;
    if (next === 1) { setStep(next); return; }
    if (next === 2) {
      if (!selection.categories.length || !active.length) return;
      if (candidate) { setStep(next); return; }
      await run(async () => {
        setCandidate(await scenes.candidate({ ...selection, omitted_questions: [] }));
        setStep(next);
      });
      return;
    }
    if (next === 3 && candidate) {
      setStep(3);
      recheck();
    }
    if (next === 4 && canLock) setStep(4);
  }

  function recheck() {
    if (!candidate) return;
    setChecked(undefined);
    void run(async () => {
      const omitted = selection.omitted_questions?.length;
      const fresh = omitted || rejections.length ? await scenes.candidate(selection) : candidate;
      if (!omitted) setCandidate(fresh);
      const source = fresh.snapshot_json;
      const reports = ruleRefs.flatMap((rule_ref) => {
        const report_ref = reportChoices[refKey(rule_ref)];
        return report_ref ? [{ rule_ref, report_ref }] : [];
      });
      const [gate, saved] = await Promise.all([scenes.gate(source, reports.length ? reports : undefined), evaluations.reports('rule')]);
      setAvailableReports(saved.filter(isAvailableReport));
      setChecked({ source, gate });
    });
  }

  function publish() {
    const release = checked?.gate.structural.snapshot?.release;
    if (!canLock || !checked || !release) return;
    const { source } = checked;
    const expected = { asset_id: release.scenario_id, version: release.version, content_hash: release.content_hash };
    void run(async () => {
      try {
        const reports = checked.gate.evaluation_reports;
        await publishScene(source, expected, reports?.length ? reports : undefined);
      } catch (err) {
        setChecked(undefined);
        setStep(3);
        if (err instanceof ScenePublishRejected) {
          if (err.detail.kind === 'gate_rejected') {
            setChecked({ source, gate: err.detail.gate });
            setError(String(err));
          }
          return;
        }
        setError(String(err));
      }
    });
  }

  function toggleQuestion(ref: Ref) {
    const omitted = selection.omitted_questions ?? [];
    edit({
      ...selection,
      omitted_questions: omitted.some((row) => refKey(row) === refKey(ref))
        ? omitted.filter((row) => refKey(row) !== refKey(ref))
        : [...omitted, ref],
    });
  }

  return (
    <section className="panel validation-wizard">
      <header className="validation-pad">
        <div className="validation-row">
          <div className="validation-inline"><code className="validation-code">{selection.scenario_id}@{selection.version}</code></div>
          <span className="validation-muted">策略来源 <AssetVersionRefChip kind="scenario" value={selection.base_ref} /></span>
        </div>
        <nav className="validation-steps" aria-label="发布向导">
          {([1, 2, 3, 4] as const).map((number) => (
            <button type="button" key={number} aria-current={number === step ? 'step' : undefined}
              aria-invalid={number === 3 && (blockers.length > 0 || checked && !checked.gate.ready) ? true : undefined}
              disabled={busy || (number === 2 && !active.length) || (number === 3 && !candidate) || (number === 4 && !canLock)}
              onClick={() => void go(number)}>{number}. {steps[number]}</button>
          ))}
        </nav>
      </header>
      <div className="validation-pad">
        <h2 ref={focus} tabIndex={-1}>{steps[step]}</h2>
        {blockers.map((rejection) => <RejectionNotice key={rejection.source} rejection={rejection} />)}
        {step === 1 && (
          <>
            {versionConflict && (
              <form className="validation-form" onSubmit={(event) => {
                event.preventDefault();
                const version = String(new FormData(event.currentTarget).get('version')).trim();
                void run(() => changeVersion(version));
              }}>
                <label>替换场景版本<input name="version" required pattern={'.*\\S.*'} disabled={busy} /></label>
                <div><button className="soft-btn" type="submit" disabled={busy}>改用版本</button></div>
              </form>
            )}
            <p className="validation-muted">按巡检类别选取已签发的规则版本。每个类别只能选入一个版本。</p>
            <div className="validation-table" role="region" aria-label="类别版本选择" tabIndex={0}>
              <table>
                <thead><tr>{['巡检类别', '规则版本', '签发引用', '启用'].map((heading) => <th scope="col" key={heading}>{heading}</th>)}</tr></thead>
                <tbody>{categoryIds.map((category) => {
                  const choices = byCategory.get(category) ?? [];
                  const chosen = selection.categories.find((row) => row.category_id === category)?.rule_ref;
                  return (
                    <tr key={category}>
                      <th scope="row"><code>{category}</code></th>
                      <td>
                        <select aria-label={`规则版本 ${category}`} disabled={busy} value={chosen ? refKey(chosen) : ''}
                          onChange={(event) => choose(category, choices.find((rule) => refKey(assetRef(rule)) === event.target.value))}>
                          <option value="">未选入</option>
                          {choices.map((rule) => <option key={refKey(assetRef(rule))} value={refKey(assetRef(rule))}>{rule.name} · {rule.rule_id}@{rule.version}</option>)}
                        </select>
                      </td>
                      <td>{chosen && <AssetVersionRefChip kind="rule" value={chosen} />}</td>
                      <td><input type="checkbox" disabled={!chosen || busy} aria-label={`启用 ${category}`} checked={active.includes(category)}
                        onChange={(event) => {
                          edit({ ...selection, active_category_ids: event.target.checked ? [...active, category] : active.filter((item) => item !== category) });
                          setCandidate(undefined);
                        }} /></td>
                    </tr>
                  );
                })}</tbody>
              </table>
            </div>
            <div className="validation-row">
              <p className="validation-muted">{selection.categories.length} 个已选类别 · {active.length} 个启用</p>
              <button className="primary-btn" disabled={busy || !active.length} onClick={() => void go(2)}>查看清单 <ArrowRight /></button>
            </div>
          </>
        )}
        {step === 2 && candidate && (
          <>
            <p className="validation-muted">{candidate.snapshot.assets.length} 项精确资产 · {active.length} 个启用类别</p>
            <AssetList snapshot={candidate.snapshot} omitted={selection.omitted_questions} toggle={toggleQuestion} />
            <div className="validation-row">
              <span className="validation-muted">问项引用随规则锁定。包内缺少对应问项时，门禁会列出受影响路径。</span>
              <button className="primary-btn" disabled={busy} onClick={() => void go(3)}>执行双门禁校验 <ArrowRight /></button>
            </div>
          </>
        )}
        {step === 3 && (
          <>
            {needsReport && <fieldset className="evaluation-policy validation-form">
              <legend>签发使用的精确评测报告</legend>
              {ruleRefs.map((ref) => {
                const key = refKey(ref);
                const options = availableReports.filter(({ snapshot }) => refKey(snapshot.report.selection.target_ref) === key);
                return <label key={key}>{ref.asset_id}@{ref.version}
                  <select disabled={busy} value={reportChoices[key] ? refKey(reportChoices[key]) : ''} onChange={(event) => {
                    const selected = options.find(({ ref: reportRef }) => refKey(reportRef) === event.target.value);
                    setReportChoices((rows) => {
                      const next = { ...rows };
                      if (selected) next[key] = selected.ref;
                      else delete next[key];
                      return next;
                    });
                    setChecked(undefined);
                  }}>
                    <option value="">{options.length ? '选择唯一报告' : '暂无此规则版本的不可变报告'}</option>
                    {options.map((row) => <option key={refKey(row.ref)} value={refKey(row.ref)}>
                      {row.snapshot.report.dataset.name} · {row.snapshot.evaluated_at} · {row.ref.content_hash.slice(-12)}
                    </option>)}
                  </select>
                </label>;
              })}
            </fieldset>}
            {checked && (canLock || !checked.gate.ready) && <GateResult gate={checked.gate} selected />}
            <div className="validation-inline">
              <button className="soft-btn" disabled={busy} onClick={recheck}>重新核证</button>
              <button className="primary-btn" disabled={busy || !canLock} onClick={() => void go(4)}>前往锁定发布快照 <ArrowRight /></button>
            </div>
          </>
        )}
        {step === 4 && canLock && (
          <div className="validation-gate passed validation-stack">
            <strong>两项门禁通过</strong>
            <p>确认签发 {selection.scenario_id}@{selection.version} 的不可变声明态快照。发布入口会再次核证引用与评测报告。</p>
            <div><button className="primary-btn" disabled={busy} onClick={publish}>确认锁定发布</button></div>
          </div>
        )}
        {busy && <p role="status" className="validation-muted">正在核对服务端回执…</p>}
        {error && <p role="alert" className="validation-error">{error}</p>}
      </div>
    </section>
  );
}

function Published({ scene, busy, compileScene, goTo }: {
  scene: Schema['PublishedScene'];
  busy: boolean;
  compileScene: () => Promise<Schema['BundleCompileResult']>;
  goTo?: OpenLink;
}) {
  const [result, setResult] = useState<Schema['BundleCompileResult']>();
  const [error, setError] = useState('');
  const { release } = scene.snapshot;

  async function compile() {
    setError('');
    try {
      setResult(await compileScene());
    } catch (err) { setError(String(err)); }
  }

  return (
    <>
      <section className="panel validation-pad">
        <div className="validation-row validation-divider">
          <div className="validation-inline"><LifecycleBadge status={release.lifecycle_status} /><AssetVersionRefChip kind="scenario" value={scene.ref} /></div>
          <button className="primary-btn" disabled={busy} onClick={() => void compile()}><Rocket />{busy ? '正在编译并回读…' : '提交编译出包'}</button>
        </div>
        <div className="validation-halves">
          <div className="validation-gate passed">
            <h2 className="validation-inline"><CheckCircle2 size={16} />声明态快照已锁定</h2>
            <p>类别 {release.categories.length} 项 · 启用 {release.active_category_ids.length} 项 · 资产 {scene.snapshot.assets.length} 项</p>
          </div>
          <div className={'validation-gate ' + (scene.bundles.length ? 'verified' : '')}>
            <h2>编译出包回执</h2>
            <p>{scene.bundles.length ? `已从发布快照回读 ${scene.bundles.length} 份 CompiledBundle` : '待编译'}</p>
          </div>
        </div>
        {scene.evaluation_lock && <div className="validation-stack">
          <h2>签发锁定的评测报告</h2>
          {scene.evaluation_lock.selections.map(({ rule_ref, report_ref }) => <div className="validation-inline" key={refKey(rule_ref)}>
            <AssetVersionRefChip kind="rule" value={rule_ref} />
            {goTo ? <EvaluationLink target={evaluationTarget('rule', { ref: rule_ref, report: report_ref })}
              open={goTo}>查看报告 {report_ref.content_hash.slice(-12)}</EvaluationLink> : <code>{report_ref.content_hash}</code>}
          </div>)}
        </div>}
        {error && <p role="alert" className="validation-error">{error}</p>}
        {result?.errors.length ? (
          <ul className="validation-checks">{result.errors.map((issue, index) => <li key={index}>{issue.stage} · <code>{issue.code}</code> · {issue.path} · {issue.detail}</li>)}</ul>
        ) : null}
        {scene.bundles.map((bundle) => {
          const preview = scene.observation_previews.find((item) => item.bundle_hash === bundle.bundle_hash);
          return (
          <article className="validation-receipt" key={bundle.bundle_hash}>
            <h2>CompiledBundle · {bundle.bundle_id} · {bundle.compiler_version}</h2>
            <dl>
              <dt>Bundle 摘要</dt><dd><code>{bundle.bundle_hash}</code></dd>
              <dt>类别目录摘要</dt><dd><code>{bundle.category_catalog.catalog_digest}</code></dd>
              <dt>来源快照</dt><dd><AssetVersionRefChip kind="scenario" value={bundle.source_snapshot_ref} /></dd>
            </dl>
            {preview && <JointObservation preview={preview} />}
            {goTo && <button className="soft-btn" onClick={() => goTo({ page: '部署与策略', ref: scene.ref, bundle: bundle.bundle_hash })}>前往部署与策略 <ArrowRight /></button>}
            <details>
              <summary>查看回读的编译包</summary>
              <pre>{JSON.stringify(bundle, null, 2)}</pre>
            </details>
          </article>
          );
        })}
      </section>
      <section className="panel validation-pad">
        <h2>快照锁定清单</h2>
        <AssetList snapshot={scene.snapshot} />
        <details><summary>查看签发的声明快照</summary><pre>{JSON.stringify(scene.snapshot, null, 2)}</pre></details>
      </section>
    </>
  );
}

type SceneView =
  | { kind: 'list'; error?: string }
  | { kind: 'opening' }
  | { kind: 'draft'; identity: string }
  | { kind: 'published'; scene: Schema['PublishedScene'] };

export function Scenes({ onCrumbs, link, open: goTo, onList, query, onQuery }: {
  onCrumbs: (crumbs: Crumb[]) => void;
  link?: Extract<WorkbenchLink, { page: '场景与发布' }>;
  open: OpenLink;
  onList: () => void;
  query: string;
  onQuery: (query: string) => void;
}) {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [rules, setRules] = useState<Rule[]>([]);
  const [drafts, setDrafts] = useState<Selection[]>([]);
  const [rejections, setRejections] = useState<PublishRejection[]>([]);
  const [view, setView] = useState<SceneView>({ kind: 'list' });
  const currentView = useRef(view);
  const listAction = useRef(onList);
  useLayoutEffect(() => { listAction.current = onList; }, [onList]);
  const [publishing, setPublishing] = useState<string[]>([]);
  const [compiling, setCompiling] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [modal, setModal] = useState(false);
  const [createError, setCreateError] = useState('');
  const [baseKey, setBaseKey] = useState('');
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const openedCreate = useRef(false);
  const keyFor = (id: string, version: string) => JSON.stringify([id, version]);
  const draft = view.kind === 'draft'
    ? drafts.find((item) => keyFor(item.scenario_id, item.version) === view.identity)
    : undefined;
  const exact = link?.ref;
  const scene = exact && view.kind === 'published' && refKey(exact) === refKey(view.scene.ref) ? view.scene : undefined;
  const opening = view.kind === 'opening';
  const listError = error || (view.kind === 'list' ? view.error : undefined);

  useLayoutEffect(() => { currentView.current = view; }, [view]);

  useEffect(() => {
    let active = true;
    void Promise.all([scenes.list(), capabilities.list()]).then(([rows, catalog]) => {
      if (!active) return;
      setEntries(rows);
      setRules(catalog.filter((row): row is Rule => row.asset_type === 'rule' && row.lifecycle_status === 'published'));
    }).catch((err: unknown) => { if (active) setError(String(err)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    const ref = exact;
    if (!ref) {
      setView((current) => current.kind === 'draft' ? current : { kind: 'list' });
      return;
    }
    const requested = { kind: 'opening' } as const;
    setView(requested);
    void scenes.read(ref).then((scene) => {
      if (refKey(scene.ref) !== refKey(ref)) throw new Error('回执与请求的场景引用不一致。');
      setView((current) => current === requested ? { kind: 'published', scene } : current);
    }).catch((err: unknown) => setView((current) => current === requested ? { kind: 'list', error: String(err) } : current));
  }, [exact]);

  useEffect(() => {
    if (!link?.create) {
      openedCreate.current = false;
      return;
    }
    if (!entries.length || openedCreate.current) return;
    openedCreate.current = true;
    setBaseKey(refKey(entries[0].ref));
    setModal(true);
    dialog.current?.showModal();
  }, [entries, link]);

  useEffect(() => {
    if (exact) {
      onCrumbs([{ label: '场景列表', go: () => listAction.current() },
        { label: scene ? name(scene.snapshot.release) : `${exact.asset_id}@${exact.version}` }]);
    } else {
      onCrumbs(draft ? [
        { label: '场景列表', go: () => setView({ kind: 'list' }) },
        { label: draft.name },
      ] : [{ label: '场景列表' }]);
    }
  }, [draft, scene, exact, onCrumbs]);

  function create(form: HTMLFormElement) {
    const data = new FormData(form);
    const base = entries.find((item) => refKey(item.ref) === baseKey);
    if (!base) return;
    const categories = base.release.categories.filter((row) => rules.some((rule) => refKey(assetRef(rule)) === refKey(row.rule_ref)));
    const scenario_id = String(data.get('id')).trim();
    const version = String(data.get('version')).trim();
    const identity = keyFor(scenario_id, version);
    if (entries.some(({ ref }) => keyFor(ref.asset_id, ref.version) === identity)
        || drafts.some((item) => keyFor(item.scenario_id, item.version) === identity)) {
      setCreateError('这个场景版本已存在。请填写新的标识或版本。');
      return;
    }
    setDrafts((rows) => [...rows, {
      scenario_id,
      version,
      name: String(data.get('name')).trim(),
      base_ref: base.ref,
      categories,
      active_category_ids: base.release.active_category_ids.filter((category) => categories.some((row) => row.category_id === category)),
      omitted_questions: [],
    }]);
    setView({ kind: 'draft', identity });
    dialog.current?.close();
    form.reset();
  }

  async function publishScene(requested: Extract<SceneView, { kind: 'draft' }>, source: string, expected: Ref, reports?: Schema['ReportSelection'][]) {
    const { identity } = requested;
    setPublishing((items) => [...items, identity]);
    try {
      const value = await scenes.publish(source, reports);
      if (refKey(value.ref) !== refKey(expected)) {
        throw new Error('签发回执与提交的场景版本不一致。');
      }
      setDrafts((rows) => rows.filter((item) => keyFor(item.scenario_id, item.version) !== identity));
      setEntries((rows) => [
        ...rows.filter((row) => refKey(row.ref) !== refKey(value.ref)),
        { ref: value.ref, release: value.snapshot.release },
      ].sort((a, b) => refKey(a.ref).localeCompare(refKey(b.ref))));
      if (currentView.current === requested) goTo({ page: '场景与发布', ref: value.ref });
    } catch (err) {
      if (err instanceof ScenePublishRejected && err.detail.kind !== 'gate_rejected') {
        const rejection = { ref: expected, source, detail: err.detail };
        setRejections((items) => [...items.filter((item) => item.source !== source), rejection]);
      }
      throw err;
    } finally {
      setPublishing((items) => items.filter((item) => item !== identity));
    }
  }

  async function changeVersion(requested: Extract<SceneView, { kind: 'draft' }>, draft: Selection, version: string) {
    const identity = keyFor(draft.scenario_id, version);
    const currentEntries = await scenes.list();
    if (currentView.current !== requested) return;
    if (drafts.some((item) => keyFor(item.scenario_id, item.version) === identity)
        || currentEntries.some(({ ref }) => keyFor(ref.asset_id, ref.version) === identity)
        || rejections.some(({ ref, detail }) => keyFor(ref.asset_id, ref.version) === identity && detail.kind === 'library_conflict')) {
      throw new Error('这个场景版本已存在。请填写新的版本。');
    }
    setDrafts((rows) => rows.map((item) => item === draft ? { ...draft, version } : item));
    setView((current) => current === requested ? { kind: 'draft', identity } : current);
  }

  async function compileScene(requested: Extract<SceneView, { kind: 'published' }>) {
    const { ref } = requested.scene;
    const identity = refKey(ref);
    setCompiling((items) => [...items, identity]);
    try {
      const result = await scenes.compile(ref);
      if (result.bundle) {
        const verified = await scenes.read(ref);
        if (refKey(verified.ref) !== identity
            || !verified.bundles.some((bundle) => bundle.bundle_hash === result.bundle?.bundle_hash)) {
          throw new Error('精确回读未返回本次编译包。');
        }
        setView((current) => current === requested ? { kind: 'published', scene: verified } : current);
      }
      return result;
    } finally {
      setCompiling((items) => items.filter((item) => item !== identity));
    }
  }

  const shownDrafts = drafts.filter((item) => matchesSearch(query, item.name, item.scenario_id));
  const shownEntries = entries.filter(({ ref, release }) => matchesSearch(query, name(release), ref.asset_id));

  return (
    <div className="center validation-stack">
      {scene && view.kind === 'published' ? (
        <Published key={refKey(scene.ref)} scene={scene} busy={compiling.includes(refKey(scene.ref))}
          compileScene={() => compileScene(view)} goTo={goTo} />
      ) : exact ? (
        listError ? <p role="alert" className="validation-error">{listError}</p>
          : <p role="status">正在按完整引用回读…</p>
      ) : view.kind === 'draft' && draft ? (
        <Wizard key={view.identity} selection={draft} rules={rules} publishScene={(source, expected, reports) => publishScene(view, source, expected, reports)}
          rejections={rejections.filter(({ ref }) => ref.asset_id === draft.scenario_id)}
          changeVersion={(version) => changeVersion(view, draft, version)}
          setSelection={(next) => setDrafts((rows) => rows.map((row) => row === draft ? next : row))} />
      ) : (
        <>
          <header className="panel center-heading list-toolbar">
            <ListSearch label="搜索场景" value={query} onChange={onQuery} />
            <button className={modal ? 'soft-btn' : 'primary-btn'} disabled={loading || opening || !entries.length} onClick={() => {
              setBaseKey(refKey(entries[0].ref));
              setCreateError('');
              setModal(true);
              dialog.current?.showModal();
            }}><Plus />新建巡检场景</button>
          </header>
          {loading && <p role="status">正在读取场景列表…</p>}
          {opening && <p role="status">正在按完整引用回读…</p>}
          {listError && <p role="alert" className="validation-error">{listError}</p>}
          {!loading && !listError && !entries.length && <section className="panel validation-pad"><h2>暂无已签发场景</h2><p className="validation-muted">需要至少一份已签发快照作为排序与映射策略来源。</p></section>}
          {!!(entries.length || drafts.length) && (
            <section className="panel validation-scene-list" aria-label="场景列表">
              {!shownDrafts.length && !shownEntries.length && <p className="validation-pad" role="status">没有符合条件的场景。</p>}
              {shownDrafts.map((item) => {
                const identity = keyFor(item.scenario_id, item.version);
                const busy = publishing.includes(identity);
                return <article className="validation-row" key={identity}>
                  <div>
                    <div className="validation-inline"><h2>{item.name}</h2><code className="validation-code">{item.scenario_id}@{item.version}</code><LifecycleBadge status="draft" /></div>
                    <p className="validation-muted">{busy ? '正在签发…' : '待核证'}</p>
                  </div>
                  <button className="soft-btn" disabled={opening || busy} onClick={() => setView({ kind: 'draft', identity })}>进入草稿 <ArrowRight /></button>
                </article>
              })}
              {shownEntries.map(({ ref, release }) => (
                <article key={refKey(ref)} className="validation-row">
                  <div>
                    <div className="validation-inline"><h2>{name(release)}</h2><code className="validation-code">{ref.asset_id}@{ref.version}</code><LifecycleBadge status={release.lifecycle_status} /></div>
                    <p className="validation-muted tabular-nums">目录 {release.categories.length} 项 · 启用 {release.active_category_ids.length} 项 · 已锁定声明快照</p>
                  </div>
                  <button className="soft-btn" disabled={opening} onClick={() => goTo({ page: '场景与发布', ref })}>进入场景 <ArrowRight /></button>
                </article>
              ))}
            </section>
          )}
        </>
      )}
      <dialog className="ref-dialog validation-dialog" ref={dialog} aria-labelledby={title} onClose={() => setModal(false)}>
        <div className="dialog-head"><Plus size={18} /><h2 id={title}>新建巡检场景</h2>
          <button type="button" className="validation-close" aria-label="关闭新建窗口" onClick={() => dialog.current?.close()}><X size={18} /></button>
        </div>
        <form className="validation-form" onSubmit={(event) => { event.preventDefault(); create(event.currentTarget); }}>
          <label>场景名称<input name="name" autoFocus required maxLength={120} pattern={'.*\\S.*'} /></label>
          <label>场景标识<input name="id" required pattern={'.*\\S.*'} /></label>
          <label>场景版本<input name="version" required defaultValue="1" pattern={'.*\\S.*'} /></label>
          <label>策略来源快照<select value={baseKey} required onChange={(event) => setBaseKey(event.target.value)}>
            {entries.map(({ ref, release }) => <option key={refKey(ref)} value={refKey(ref)}>{name(release)} · {ref.asset_id}@{ref.version}</option>)}
          </select></label>
          {createError && <p role="alert" className="validation-error">{createError}</p>}
          <div className="validation-inline">
            <button className="primary-btn" type="submit">进入发布向导</button>
            <button className="soft-btn" type="button" onClick={() => dialog.current?.close()}>取消</button>
          </div>
        </form>
      </dialog>
    </div>
  );
}
