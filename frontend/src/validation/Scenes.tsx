import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { ClipboardEvent } from 'react';
import { ArrowRight, CheckCircle2, Plus, Rocket, X } from 'lucide-react';
import { assetRef, capabilities, evaluations, isAvailableReport, scenes, ScenePublishRejected } from '../api/workbench';
import type { CatalogAsset, Schema } from '../api/workbench';
import type { Crumb } from '../TopBar';
import { AssetVersionRefChip, LifecycleBadge, ListSearch, matchesSearch } from '../components';
import { GateResult } from '../GateResult';
import { refKey } from '../algorithm/ast';
import type { WorkbenchLink } from '../inspection/common';
import { EvaluationLink, evaluationTarget } from './evaluationLinks';
import type { OpenLink } from './evaluationLinks';
import { ScenePipeline } from './ScenePipeline';

type Ref = Schema['AssetVersionRef'];
type Entry = Schema['SceneListItem'];
type Snapshot = Schema['DeclarativeSnapshot'];
type Member = Snapshot['assets'][number];
type Selection = Schema['SceneSelection'];
type Registration = Schema['ManagedSceneDraft'];
type DraftSelection = Omit<Selection, 'base_ref'> & { base_ref?: Ref };
type Rule = Extract<CatalogAsset, { asset_type: 'rule' }>;
type ReportChoices = Record<string, Ref>;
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
const multiIdentifier = /[\s,;，；、|]/u;

function name(release: Entry['release']) {
  return typeof release.metadata?.name === 'string' ? release.metadata.name : release.scenario_id;
}

function sameKeys(left: string[], right: string[]) {
  return left.length === right.length && JSON.stringify(left.sort()) === JSON.stringify(right.sort());
}

function matchesSelection(release: Snapshot['release'], draft: DraftSelection) {
  const categoryKeys = (rows: Selection['categories']) =>
    rows.map(({ category_id, rule_ref }) => JSON.stringify([category_id, refKey(rule_ref)]));
  return release.scenario_id === draft.scenario_id && release.version === draft.version
    && sameKeys(categoryKeys(release.categories), categoryKeys(draft.categories))
    && sameKeys([...release.active_category_ids], [...draft.active_category_ids]);
}

function matchesReports(left: Schema['ReportSelection'][], right: Schema['ReportSelection'][]) {
  const keys = (rows: Schema['ReportSelection'][]) =>
    rows.map(({ rule_ref, report_ref }) => JSON.stringify([refKey(rule_ref), refKey(report_ref)]));
  return sameKeys(keys(left), keys(right));
}

function memberRef(asset: Member): Ref {
  if (asset.asset_type === 'subject' || asset.asset_type === 'question' || asset.asset_type === 'rule' || asset.asset_type === 'tool') return assetRef(asset);
  const asset_id = asset.asset_type === 'prompt_master' ? asset.master_id
    : asset.asset_type === 'shared_component' ? asset.component_id : asset.policy_id;
  return { asset_id, version: asset.version, content_hash: asset.content_hash };
}

function blocksPublish(rejection: PublishRejection, selection: DraftSelection, checked?: CheckedCandidate) {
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
        <p><code>{detail.code}</code>{detail.code === 'revision_conflict' && ' · 此精确版本已有签发记录。请回到清单核对。'}</p>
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

function RulePicker({ rules, included, add }: {
  rules: Rule[];
  included: Selection['categories'];
  add: (rules: Rule[]) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const [query, setQuery] = useState('');
  const [pending, setPending] = useState<Rule[]>([]);
  const used = new Set(included.map(({ category_id }) => category_id));
  const shown = rules.filter((rule) => matchesSearch(query, rule.name, rule.rule_id, rule.version, rule.category_id));
  return <>
    <button className="soft-btn" type="button" onClick={() => {
      setQuery('');
      setPending([]);
      dialog.current?.showModal();
    }}><Plus />添加已发布算法</button>
    <dialog className="ref-dialog validation-dialog scene-picker" ref={dialog} aria-labelledby={title}>
      <div className="dialog-head"><h2 id={title}>添加已发布算法</h2>
        <button type="button" className="validation-close" aria-label="关闭算法选择" onClick={() => dialog.current?.close()}><X size={18} /></button>
      </div>
      <div className="validation-pad">
        <ListSearch label="搜索已发布算法" value={query} onChange={setQuery} />
        {!shown.length && <p role="status">没有符合条件的已发布算法。</p>}
        <div className="scene-picker-results">
          {shown.map((rule) => {
            const ref = assetRef(rule);
            const selected = pending.includes(rule);
            const blocked = used.has(rule.category_id) || (!selected && pending.some((row) => row.category_id === rule.category_id));
            return <div className="scene-picker-result" key={refKey(ref)}>
              <label><input type="checkbox" checked={selected} disabled={blocked} onChange={(event) => {
                setPending(event.target.checked ? [...pending, rule] : pending.filter((row) => row !== rule));
              }} /> {rule.name} · {rule.category_id}{blocked && '（类别已选）'}</label>
              <AssetVersionRefChip kind="rule" value={ref} />
            </div>;
          })}
        </div>
        <div className="validation-row">
          <span role="status">已选 {pending.length} 项</span>
          <div className="validation-inline">
            <button type="button" className="soft-btn" onClick={() => dialog.current?.close()}>取消</button>
            <button type="button" className="primary-btn" disabled={!pending.length} onClick={() => {
              dialog.current?.close();
              add(pending);
            }}>确认添加</button>
          </div>
        </div>
      </div>
    </dialog>
  </>;
}

function Wizard({ selection, setSelection, reportChoices, setReportChoices, rules, templates, device, publishScene, rejections, pendingReport }: {
  selection: DraftSelection;
  setSelection: (selection: DraftSelection) => void;
  reportChoices: ReportChoices;
  setReportChoices: (choices: ReportChoices) => void;
  rules: Rule[];
  templates: Entry[];
  device: string;
  publishScene: (source: string, expected: Ref, template: Ref, reports: Schema['ReportSelection'][]) => Promise<void>;
  rejections: PublishRejection[];
  pendingReport?: Schema['StoredEvaluation'];
}) {
  const [step, setStep] = useState<Step>(1);
  const [candidate, setCandidate] = useState<Schema['SceneCandidate']>();
  const [checked, setChecked] = useState<CheckedCandidate>();
  const [availableReports, setAvailableReports] = useState<Schema['StoredEvaluation'][]>([]);
  const [reading, setReading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const readRequest = useRef<symbol | undefined>(undefined);
  const publishing = useRef(false);
  const focus = useRef<HTMLHeadingElement>(null);
  const active = selection.active_category_ids;
  const blockers = rejections.filter((rejection) => blocksPublish(rejection, selection, checked));
  const verifiedRelease = checked?.gate.structural.snapshot?.release;
  const template = templates.find((row) => selection.base_ref && refKey(row.ref) === refKey(selection.base_ref));
  const canPrepare = !!template && !!active.length;
  const [reportError, setReportError] = useState('');
  const ruleRefs = [...new Map(selection.categories.map(({ rule_ref }) => [refKey(rule_ref), rule_ref])).values()];
  const reports = ruleRefs.flatMap((rule_ref) => {
    const report_ref = reportChoices[refKey(rule_ref)];
    return report_ref ? [{ rule_ref, report_ref }] : [];
  });
  const canLock = !!template && !reading && checked?.gate.ready === true && blockers.length === 0
    && !!verifiedRelease && matchesSelection(verifiedRelease, selection)
    && reports.length === ruleRefs.length && matchesReports(checked.gate.evaluation_reports ?? [], reports);
  const pendingRule = pendingReport?.snapshot.report.selection.target_ref;

  useEffect(() => { focus.current?.focus(); }, [step]);
  useLayoutEffect(() => () => { readRequest.current = undefined; }, []);

  function stopReading() {
    readRequest.current = undefined;
    setReading(false);
  }

  function invalidateCheck() {
    stopReading();
    setChecked(undefined);
    setError('');
  }

  function edit(next: DraftSelection, keepChecklist = false) {
    invalidateCheck();
    setSelection(next);
    if (!keepChecklist) setCandidate(undefined);
  }

  async function read(task: (current: () => boolean) => Promise<void>) {
    const request = Symbol();
    readRequest.current = request;
    const current = () => readRequest.current === request;
    setReading(true);
    setError('');
    try { await task(current); }
    catch (err) { if (current()) setError(String(err)); }
    finally { if (current()) stopReading(); }
  }

  function go(next: Step) {
    if (publishing.current || next === step) return;
    stopReading();
    if (next === 1) { setStep(next); return; }
    if (next === 2) {
      if (!template || !canPrepare) return;
      if (candidate) { setStep(next); return; }
      void read(async (current) => {
        const fresh = await scenes.candidate({ ...selection, base_ref: template.ref, omitted_questions: [] });
        if (!current()) return;
        if (!matchesSelection(fresh.snapshot.release, selection)) throw new Error('候选回执与当前场景选集不一致。');
        setCandidate(fresh);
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
    if (!candidate || !template || publishing.current) return;
    setChecked(undefined);
    void read(async (current) => {
      const omitted = selection.omitted_questions?.length;
      const fresh = omitted || rejections.length ? await scenes.candidate({ ...selection, base_ref: template.ref }) : candidate;
      if (!current()) return;
      if (!matchesSelection(fresh.snapshot.release, selection)) throw new Error('候选回执与当前场景选集不一致。');
      if (!omitted) setCandidate(fresh);
      const source = fresh.snapshot_json;
      if (!fresh.template_ref || refKey(fresh.template_ref) !== refKey(template.ref))
        throw new Error('候选回执与当前精确模板不一致。');
      const [gate, saved] = await Promise.allSettled([scenes.gate(source, reports, template.ref), evaluations.reports('rule')]);
      if (!current()) return;
      setAvailableReports(saved.status === 'fulfilled' ? saved.value.filter(isAvailableReport) : []);
      setReportError(saved.status === 'rejected' ? String(saved.reason) : '');
      if (gate.status === 'rejected') throw gate.reason;
      const verified = gate.value.structural.snapshot?.release;
      if (gate.value.ready && (!verified || !matchesSelection(verified, selection)
          || verified.content_hash !== fresh.snapshot.release.content_hash
          || reports.length !== ruleRefs.length || !matchesReports(gate.value.evaluation_reports ?? [], reports))) {
        throw new Error('核证回执与当前候选或精确报告选择不一致。请重新核证。');
      }
      setChecked({ source, gate: gate.value });
    });
  }

  async function publish() {
    const release = checked?.gate.structural.snapshot?.release;
    if (publishing.current || readRequest.current || !canLock || !checked || !release || !template) return;
    const { source } = checked;
    const expected = { asset_id: release.scenario_id, version: release.version, content_hash: release.content_hash };
    publishing.current = true;
    setBusy(true);
    setError('');
    try {
      await publishScene(source, expected, template.ref, reports);
    } catch (err) {
      setChecked(undefined);
      setStep(3);
      if (!(err instanceof ScenePublishRejected) || err.detail.kind === 'gate_rejected') setError(String(err));
      if (err instanceof ScenePublishRejected && err.detail.kind === 'gate_rejected' && !err.detail.gate.ready) {
        setChecked({ source, gate: err.detail.gate });
      }
    } finally {
      publishing.current = false;
      setBusy(false);
    }
  }

  function toggleQuestion(ref: Ref) {
    const omitted = selection.omitted_questions ?? [];
    edit({
      ...selection,
      omitted_questions: omitted.some((row) => refKey(row) === refKey(ref))
        ? omitted.filter((row) => refKey(row) !== refKey(ref))
        : [...omitted, ref],
    }, true);
  }

  return (
    <section className="panel validation-wizard">
      <header className="validation-pad">
        <div className="validation-row">
          <div className="validation-inline"><code className="validation-code">{selection.scenario_id}@{selection.version}</code></div>
          <p className="validation-muted">管理登记设备 <code>{device}</code> · 安装与在线状态需宿主证据</p>
        </div>
        <nav className="validation-steps" aria-label="发布向导">
          {([1, 2, 3, 4] as const).map((number) => (
            <button type="button" key={number} aria-current={number === step ? 'step' : undefined}
              aria-invalid={number === 3 && (blockers.length > 0 || checked && !checked.gate.ready) ? true : undefined}
              disabled={busy || (number === 2 && !canPrepare) || (number === 3 && !candidate) || (number === 4 && !canLock)}
              onClick={() => void go(number)}>{number}. {steps[number]}</button>
          ))}
        </nav>
      </header>
      <div className="validation-pad">
        <h2 ref={focus} tabIndex={-1}>{steps[step]}</h2>
        {blockers.map((rejection) => <RejectionNotice key={rejection.source} rejection={rejection} />)}
        {step === 1 && (
          <>
            <label className="scene-template">策略与提示词来源
              <select value={template ? refKey(template.ref) : ''} disabled={busy || !templates.length} onChange={(event) => {
                edit({ ...selection, base_ref: templates.find((row) => refKey(row.ref) === event.target.value)?.ref });
              }}>
                <option value="">{templates.length ? '选择精确签发快照' : '缺少已签发模板'}</option>
                {templates.map(({ ref, release }) => <option key={refKey(ref)} value={refKey(ref)}>
                  {name(release)} · {ref.asset_id}@{ref.version} · {ref.content_hash}
                </option>)}
              </select>
            </label>
            {template && <AssetVersionRefChip kind="scenario" value={template.ref} />}
            {!templates.length && <p role="status">场景资产库暂无已签发模板。补齐精确策略和提示词来源后可生成候选。</p>}
            {template && !template.release.prompt_master_refs?.length && <p className="validation-muted">所选模板未锁定提示词主声明。</p>}
            <div className="validation-row validation-divider">
              <h3>场景内算法选集（{selection.categories.length}）</h3>
              <RulePicker rules={rules} included={selection.categories} add={(rows) => {
                edit({
                  ...selection,
                  categories: [...selection.categories, ...rows.map((rule) => ({ category_id: rule.category_id, rule_ref: assetRef(rule) }))].sort((a, b) => a.category_id.localeCompare(b.category_id)),
                  active_category_ids: [...active, ...rows.map((rule) => rule.category_id)],
                });
              }} />
            </div>
            {!selection.categories.length && <p className="validation-muted">当前场景尚未配置巡检算法。</p>}
            {selection.categories.map(({ category_id, rule_ref }) => (
              <div className="validation-row validation-divider" key={category_id}>
                <div className="validation-inline">
                  <label><input type="checkbox" disabled={busy} aria-label={`启用 ${category_id}`} checked={active.includes(category_id)}
                    onChange={(event) => {
                      edit({ ...selection, active_category_ids: event.target.checked ? [...active, category_id] : active.filter((id) => id !== category_id) });
                    }} /> {category_id}</label>
                  <AssetVersionRefChip kind="rule" value={rule_ref} />
                </div>
                <button className="soft-btn" disabled={busy} aria-label={`移除 ${category_id}`} onClick={() => {
                  edit({ ...selection, categories: selection.categories.filter((row) => row.category_id !== category_id),
                    active_category_ids: active.filter((id) => id !== category_id), omitted_questions: [] });
                }}>移除</button>
              </div>
            ))}
            <div className="validation-row">
              <p className="validation-muted">{selection.categories.length} 个已选类别 · {active.length} 个启用 · 所有已选规则均需通过门禁</p>
              <button className="primary-btn" disabled={busy || !canPrepare} onClick={() => void go(2)}>查看清单 <ArrowRight /></button>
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
            {reportError && <p role="alert">评测报告目录读取失败 · {reportError}</p>}
            <fieldset className="evaluation-policy validation-form">
              <legend>签发使用的精确评测报告</legend>
              {pendingReport && pendingRule && ruleRefs.some((ref) => refKey(ref) === refKey(pendingRule)) &&
                refKey(reportChoices[refKey(pendingRule)] ?? pendingRule) !== refKey(pendingReport.ref) && <div className="validation-inline">
                  <span>{pendingReport.snapshot.report.dataset.name} · 待确认</span>
                  <button type="button" className="action" disabled={busy} onClick={() => {
                    invalidateCheck();
                    setReportChoices({ ...reportChoices, [refKey(pendingRule)]: pendingReport.ref });
                  }}>确认使用带入的评测报告</button>
                </div>}
              {ruleRefs.map((ref) => {
                const key = refKey(ref);
                const options = availableReports.filter(({ snapshot }) => refKey(snapshot.report.selection.target_ref) === key);
                return <label key={key}>{ref.asset_id}@{ref.version}
                  <select disabled={busy} value={reportChoices[key] ? refKey(reportChoices[key]) : ''} onChange={(event) => {
                    const selected = options.find(({ ref: reportRef }) => refKey(reportRef) === event.target.value);
                    const next = { ...reportChoices };
                    if (selected) next[key] = selected.ref;
                    else delete next[key];
                    invalidateCheck();
                    setReportChoices(next);
                  }}>
                    <option value="">{options.length ? '选择唯一报告' : '暂无此规则版本的不可变报告'}</option>
                    {options.map((row) => <option key={refKey(row.ref)} value={refKey(row.ref)}>
                      {row.snapshot.report.dataset.name} · {row.snapshot.evaluated_at} · {row.ref.content_hash.slice(-12)}
                    </option>)}
                  </select>
                </label>;
              })}
            </fieldset>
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
            <div><button className="primary-btn" disabled={busy} onClick={() => void publish()}>确认锁定发布</button></div>
          </div>
        )}
        {(busy || reading) && <p role="status" className="validation-muted">正在核对服务端回执…</p>}
        {error && <p role="alert" className="validation-error">{error}</p>}
      </div>
      <ScenePipeline selection={selection} snapshot={candidate?.snapshot} />
    </section>
  );
}

function Published({ scene, busy, compileScene, goTo, initialBundle }: {
  scene: Schema['PublishedScene'];
  busy: boolean;
  compileScene: () => Promise<Schema['BundleCompileResult']>;
  goTo?: OpenLink;
  initialBundle?: string;
}) {
  const [result, setResult] = useState<Schema['BundleCompileResult']>();
  const [error, setError] = useState('');
  const { release } = scene.snapshot;

  async function compile() {
    setError('');
    try {
      setResult(await compileScene());
    } catch (err) {
      const detail = String(err);
      setError(detail.includes('scene_engineering_unavailable')
        ? '工程配置缺失或无效。请核对服务端 JIMU_SCENE_ENGINEERING（scene_engineering_unavailable）。'
        : detail);
    }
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
            <p>{scene.device_association ? <>管理登记设备 <code>{scene.device_association.device_id}</code></> : '此精确发布缺少管理设备关联'}</p>
            <p>类别 {release.categories.length} 项 · 启用 {release.active_category_ids.length} 项 · 资产 {scene.snapshot.assets.length} 项</p>
            {scene.template_ref && <details><summary>技术元数据</summary><p>签发模板</p>
              <AssetVersionRefChip kind="scenario" value={scene.template_ref} /></details>}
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
      </section>
      <ScenePipeline key={initialBundle} scene={scene} goTo={goTo} initialBundle={initialBundle} />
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

export function useSceneDraftWorkspace() {
  const [drafts, setDrafts] = useState<Record<string, DraftSelection>>({});
  const [draftReports, setDraftReports] = useState<Record<string, ReportChoices>>({});
  const [pendingReports, setPendingReports] = useState<Record<string, Schema['StoredEvaluation']>>({});
  return { drafts, setDrafts, draftReports, setDraftReports, pendingReports, setPendingReports };
}

export function Scenes({ onCrumbs, link, open: goTo, onList, query, onQuery, workspace }: {
  onCrumbs: (crumbs: Crumb[]) => void;
  link?: Extract<WorkbenchLink, { page: '场景与发布' }>;
  open: OpenLink;
  onList: () => void;
  query: string;
  onQuery: (query: string) => void;
  workspace: ReturnType<typeof useSceneDraftWorkspace>;
}) {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [rules, setRules] = useState<Rule[]>([]);
  const [registrations, setRegistrations] = useState<Registration[]>([]);
  const { drafts, setDrafts, draftReports, setDraftReports, pendingReports, setPendingReports } = workspace;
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
  const [creating, setCreating] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const openedCreate = useRef(false);
  const keyFor = (id: string, version: string) => JSON.stringify([id, version]);
  const registration = view.kind === 'draft'
    ? registrations.find((item) => keyFor(item.scenario_id, item.version) === view.identity)
    : undefined;
  const draft = useMemo(() => view.kind === 'draft' && registration
    ? drafts[view.identity] ?? {
      scenario_id: registration.scenario_id,
      version: registration.version,
      name: registration.scenario_id,
      categories: [],
      active_category_ids: [],
    }
    : undefined, [view, registration, drafts]);
  const exact = link?.ref;
  const scene = exact && view.kind === 'published' && refKey(exact) === refKey(view.scene.ref) ? view.scene : undefined;
  const opening = view.kind === 'opening';
  const [draftError, setDraftError] = useState('');
  const [catalogError, setCatalogError] = useState('');
  const [incoming, setIncoming] = useState<Schema['StoredEvaluation']>();
  const [incomingError, setIncomingError] = useState('');
  const reportRef = link?.report;
  const incomingRule = incoming && rules.find((rule) =>
    refKey(assetRef(rule)) === refKey(incoming.snapshot.report.selection.target_ref));
  const listError = error || (view.kind === 'list' ? view.error : undefined);

  useLayoutEffect(() => { currentView.current = view; }, [view]);

  useEffect(() => {
    let active = true;
    void scenes.list().then((rows) => { if (active) setEntries(rows); })
      .catch((err: unknown) => { if (active) setError(String(err)); })
      .finally(() => { if (active) setLoading(false); });
    void scenes.drafts().then((rows) => { if (active) setRegistrations(rows); })
      .catch((err: unknown) => { if (active) setDraftError(String(err)); });
    void capabilities.list().then((catalog) => {
      if (active) setRules(catalog.filter((row): row is Rule => row.asset_type === 'rule' && row.lifecycle_status === 'published'));
    }).catch((err: unknown) => { if (active) setCatalogError(String(err)); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    setIncoming(undefined);
    setIncomingError('');
    if (reportRef) void evaluations.read(reportRef).then((report) => {
      if (!active) return;
      if (refKey(report.ref) !== refKey(reportRef) || report.snapshot.report.selection.kind !== 'rule'
          || report.snapshot.gate_status !== 'passed' || report.snapshot.report.status !== 'passed')
        throw new Error('该精确报告未通过场景准入所需的评测。');
      setIncoming(report);
    }).catch((reason) => { if (active) setIncomingError(String(reason)); });
    return () => { active = false; };
  }, [reportRef]);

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
    if (loading || openedCreate.current) return;
    openedCreate.current = true;
    setModal(true);
    dialog.current?.showModal();
  }, [loading, link]);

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

  async function create(form: HTMLFormElement) {
    if (creating) return;
    const data = new FormData(form);
    const scenario_id = String(data.get('scenario_id')).trim();
    const device_id = String(data.get('device_id')).trim();
    if (![scenario_id, device_id].every((value) => value && !multiIdentifier.test(value))) {
      setCreateError('请输入一个场景 ID 和一个设备 ID。标识必须非空且不能含分隔符。');
      return;
    }
    setCreateError('');
    setCreating(true);
    try {
      const saved = await scenes.register({ scenario_id, device_id });
      const confirmed = (await scenes.drafts()).find((row) =>
        row.scenario_id === saved.scenario_id && row.version === saved.version);
      if (saved.scenario_id !== scenario_id || saved.device_id !== device_id || confirmed?.device_id !== device_id) {
        throw new Error('登记回读与本次场景和设备标识不一致。');
      }
      setRegistrations((rows) => [...rows.filter((row) => row.scenario_id !== saved.scenario_id), confirmed]);
      enterDraft(confirmed);
      dialog.current?.close();
      form.reset();
    } catch (err) {
      setCreateError(String(err));
    } finally {
      setCreating(false);
    }
  }

  function enterDraft(item: Registration) {
    const identity = keyFor(item.scenario_id, item.version);
    if (reportRef) {
      if (!incoming || !incomingRule) return;
      const previous: DraftSelection = drafts[identity] ?? {
        scenario_id: item.scenario_id, version: item.version, name: item.scenario_id,
        categories: [], active_category_ids: [],
      };
      const ref = assetRef(incomingRule);
      const selected = previous.categories.find((row) => row.category_id === incomingRule.category_id);
      if (selected && refKey(selected.rule_ref) !== refKey(ref)) {
        setIncomingError('此草稿已选择同类别的其他版本。请先在草稿中调整算法选集。');
        return;
      }
      if (!selected) setDrafts((rows) => ({ ...rows, [identity]: {
        ...previous, categories: [...previous.categories, { category_id: incomingRule.category_id, rule_ref: ref }],
        active_category_ids: [...previous.active_category_ids, incomingRule.category_id],
      } }));
      setPendingReports((rows) => ({ ...rows, [identity]: incoming }));
    }
    setView({ kind: 'draft', identity });
  }

  function pasteIdentifier(event: ClipboardEvent<HTMLInputElement>) {
    if (multiIdentifier.test(event.clipboardData.getData('text').trim())) {
      event.preventDefault();
      setCreateError('一次只能录入一个标识。');
    }
  }

  async function publishScene(requested: Extract<SceneView, { kind: 'draft' }>, source: string, expected: Ref, template: Ref, reports: Schema['ReportSelection'][]) {
    const { identity } = requested;
    setPublishing((items) => [...items, identity]);
    try {
      const value = await scenes.publish(source, reports, template);
      if (refKey(value.ref) !== refKey(expected)) {
        throw new Error('签发回执与提交的场景版本不一致。');
      }
      const confirmed = await scenes.read(expected);
      const device = registrations.find((row) => keyFor(row.scenario_id, row.version) === identity)?.device_id;
      if (refKey(confirmed.ref) !== refKey(expected) || !confirmed.device_association
          || refKey(confirmed.device_association.release_ref) !== refKey(expected)
          || confirmed.device_association.device_id !== device
          || !confirmed.template_ref || refKey(confirmed.template_ref) !== refKey(template)
          || !confirmed.evaluation_lock
            || refKey(confirmed.evaluation_lock.release_ref) !== refKey(expected)
            || !matchesReports(confirmed.evaluation_lock.selections, reports)
            || !matchesSelection(confirmed.snapshot.release, drafts[identity])) {
        throw new Error('签发回读与本次设备、模板、规则或报告锁不一致。');
      }
      setRegistrations((rows) => rows.filter((item) => keyFor(item.scenario_id, item.version) !== identity));
      setEntries((rows) => [
        ...rows.filter((row) => refKey(row.ref) !== refKey(value.ref)),
        { ref: confirmed.ref, release: confirmed.snapshot.release, device_association: confirmed.device_association },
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

  const shownDrafts = registrations.filter((item) => matchesSearch(query, item.scenario_id, item.device_id));
  const shownEntries = entries.filter(({ ref, release, device_association }) => matchesSearch(query, name(release), ref.asset_id, device_association?.device_id ?? ''));

  return (
    <div className="center validation-stack">
      {scene && view.kind === 'published' ? (
        <Published key={refKey(scene.ref)} scene={scene} busy={compiling.includes(refKey(scene.ref))}
          compileScene={() => compileScene(view)} goTo={goTo}
          initialBundle={exact && refKey(exact) === refKey(scene.ref) ? link?.bundle : undefined} />
      ) : exact ? (
        listError ? <p role="alert" className="validation-error">{listError}</p>
          : <p role="status">正在按完整引用回读…</p>
      ) : view.kind === 'draft' && draft && registration ? (
        <>
        {catalogError && <p role="alert">算法目录读取失败 · {catalogError}</p>}
        {error && <p role="alert">模板目录读取失败 · {error}</p>}
        <Wizard key={view.identity} templates={entries} device={registration.device_id} selection={draft} rules={rules} publishScene={(source, expected, template, reports) => publishScene(view, source, expected, template, reports)}
          pendingReport={pendingReports[view.identity]}
          rejections={rejections.filter(({ ref }) => ref.asset_id === draft.scenario_id)}
          reportChoices={draftReports[view.identity] ?? {}}
          setReportChoices={(next) => setDraftReports((rows) => ({ ...rows, [view.identity]: next }))}
          setSelection={(next) => setDrafts((rows) => ({ ...rows, [view.identity]: next }))} />
        </>
      ) : (
        <>
          <header className="panel center-heading list-toolbar">
            <h2>场景发布清单</h2>
            <ListSearch label="搜索场景" value={query} onChange={onQuery} />
            <button className={modal ? 'soft-btn' : 'primary-btn'} disabled={opening || (!!reportRef && !incomingRule)} onClick={() => {
              setCreateError('');
              setModal(true);
              dialog.current?.showModal();
            }}><Plus />新建巡检场景</button>
          </header>
          {incoming && incomingRule && <p role="status" className="panel validation-pad">
            {incomingRule.name} · v{incomingRule.version}。选择已有草稿或新建场景，随后确认带入的报告。
          </p>}
          {reportRef && !incomingError && !incomingRule && <p role="status">正在核对报告及已发布规则版本…</p>}
          {incomingError && <p role="alert">{incomingError}</p>}
          {loading && <p role="status">正在读取场景列表…</p>}
          {opening && <p role="status">正在按完整引用回读…</p>}
          {listError && <p role="alert" className="validation-error">{listError}</p>}
          {draftError && <p role="alert">管理登记读取失败 · {draftError}</p>}
          {!loading && !listError && !entries.length && !registrations.length && <section className="panel validation-pad"><h2>暂无已签发场景</h2><p className="validation-muted">需要至少一份已签发快照作为排序与映射策略来源。</p></section>}
          {!!(entries.length || registrations.length) && (
            <section className="panel validation-scene-list" aria-label="场景列表">
              {!shownDrafts.length && !shownEntries.length && <p className="validation-pad" role="status">没有符合条件的场景。</p>}
              {shownDrafts.map((item) => {
                const identity = keyFor(item.scenario_id, item.version);
                const busy = publishing.includes(identity);
                return <article className="validation-row" key={identity}>
                  <div>
                    <div className="validation-inline"><h2>{item.scenario_id}</h2><code className="validation-code">{item.scenario_id}@{item.version}</code><LifecycleBadge status="draft" /></div>
                    <p className="validation-muted">管理登记设备 <code>{item.device_id}</code> · {busy ? '正在签发…' : '待核证'}</p>
                  </div>
                  <button className="soft-btn" disabled={opening || busy || (!!reportRef && !incomingRule)}
                    onClick={() => enterDraft(item)}>{reportRef ? '加入此草稿' : '进入草稿'} <ArrowRight /></button>
                </article>
              })}
              {shownEntries.map(({ ref, release, device_association }) => (
                <article key={refKey(ref)} className="validation-row">
                  <div>
                    <div className="validation-inline"><h2>{name(release)}</h2><code className="validation-code">{ref.asset_id}@{ref.version}</code><LifecycleBadge status={release.lifecycle_status} /></div>
                    <p className="validation-muted tabular-nums">{device_association ? `管理登记设备 ${device_association.device_id}` : '缺少管理设备关联'} · 目录 {release.categories.length} 项 · 启用 {release.active_category_ids.length} 项 · 已锁定声明快照</p>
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
        <form className="validation-form" onSubmit={(event) => { event.preventDefault(); void create(event.currentTarget); }}>
          <label>场景 ID（scenario_id）<input name="scenario_id" autoFocus required maxLength={120} disabled={creating} onPaste={pasteIdentifier} /></label>
          <label>设备 ID（device_id）<input name="device_id" required maxLength={120} disabled={creating} onPaste={pasteIdentifier} /></label>
          <p className="validation-muted">设备目录未接入。请输入单个设备标识，安装与运行状态由宿主记录提供。</p>
          {createError && <p role="alert" className="validation-error">{createError}</p>}
          <div className="validation-inline">
            <button className="primary-btn" type="submit" disabled={creating}>创建场景</button>
            <button className="soft-btn" type="button" onClick={() => dialog.current?.close()}>取消</button>
          </div>
        </form>
      </dialog>
    </div>
  );
}
