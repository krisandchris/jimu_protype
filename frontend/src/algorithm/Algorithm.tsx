import { useEffect, useRef, useState } from 'react';
import type { RefObject } from 'react';
import { GitBranch } from 'lucide-react';
import { assetRef, capabilities, ruleDrafts } from '../api/workbench';
import type { CatalogAsset, Schema } from '../api/workbench';
import type { Crumb } from '../TopBar';
import { AssetVersionRefChip, LifecycleBadge, ListSearch, matchesSearch } from '../components';
import type { WorkbenchLink } from '../inspection/common';
import { AssemblyStart, ManualStart } from './AssemblyStart';
import { Composer } from './Composer';
import type { AssemblyAdapter } from './Composer';
import { RuleEditor } from './RuleEditor';
import { RuleRelease } from './RuleRelease';
import { AstTree } from './Conditions';
import { refKey } from './ast';
import type { Rule } from './ast';
import { EvaluationLink, evaluationTarget } from '../validation/evaluationLinks';
import type { OpenLink } from '../validation/evaluationLinks';
import './algorithm.css';

type Origin = 'draft' | 'revision';
type Task = { source: Rule; origin: Origin };
export type AlgorithmListState = { query: string; filter: Origin | 'all'; revisions: Task[] };
export type NavigateGuard = (next: () => void) => void;
const originLabel: Record<Origin, string> = { draft: '规则草稿', revision: '发起的发布修订' };
const lifecycle: Record<Rule['lifecycle_status'], string> = {
  draft: '草稿', candidate: '候选', review: '评审中', approved: '已通过',
  published: '已发布', deprecated: '已弃用', archived: '已归档',
};

function nextDraft(source: Rule, versions: Rule[]): Rule {
  const base = source.version.split('.draft')[0];
  let serial = 1;
  while (versions.some((r) => r.rule_id === source.rule_id && r.version === `${base}.draft.${serial}`)) serial++;
  return { ...source, version: `${base}.draft.${serial}`, lifecycle_status: 'draft' };
}

export function Algorithm({ onCrumbs, navigation, adapter, link, openAssembly, onHome, onSavedNew, requirement, setRequirement, listState, setListState, goTo }: {
  onCrumbs: (crumbs: Crumb[]) => void;
  navigation: RefObject<NavigateGuard | null>;
  adapter?: AssemblyAdapter;
  openAssembly: (mode: 'agent' | 'manual') => void;
  onHome: () => void;
  onSavedNew: (ref: Schema['AssetVersionRef']) => void;
  requirement: string;
  setRequirement: (text: string) => void;
  listState: AlgorithmListState;
  setListState: (state: AlgorithmListState) => void;
  link?: Extract<WorkbenchLink, { page: '算法工作台' }>;
  goTo?: OpenLink;
}) {
  const [catalog, setCatalog] = useState<CatalogAsset[]>([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const { query, filter, revisions } = listState;
  const [target, setTarget] = useState('');
  const [task, setTask] = useState<Task>();
  const [rule, setRule] = useState<Rule>();
  const [receipt, setReceipt] = useState<Rule>();
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const saveInFlight = useRef(false);
  const compose = link?.assembly === 'agent';
  const creating = link?.assembly === 'manual' || link?.create;
  const homeAction = useRef(onHome);
  useEffect(() => { homeAction.current = onHome; }, [onHome]);
  const [exact, setExact] = useState(link?.ref);
  const leave = useRef<HTMLDialogElement>(null);
  const pending = useRef<(() => void) | undefined>(undefined);
  const rules = catalog.filter((row) => row.asset_type === 'rule');
  const questions = catalog.filter((row) => row.asset_type === 'question');
  const exactRule = exact && rules.find((row) => refKey(assetRef(row)) === refKey(exact));
  const activeRevisionIds = new Set(revisions.map((r) => refKey(assetRef(r.source))));
  const tasks: Task[] = [
    ...rules.filter((row) => row.lifecycle_status === 'draft' &&
      !activeRevisionIds.has(refKey(assetRef(row)))).map((row): Task => ({ source: row, origin: 'draft' })),
    ...revisions,
  ];
  const published = rules.filter((row) => row.lifecycle_status === 'published' && !activeRevisionIds.has(refKey(assetRef(row))));

  useEffect(() => {
    let active = true;
    void capabilities.list().then((data) => { if (active) setCatalog(data); })
      .catch((e) => { if (active) setError(String(e)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    const guard: NavigateGuard = (next) => {
      if (saveInFlight.current) return;
      if (!dirty) return next();
      pending.current = next;
      if (!leave.current?.open) leave.current?.showModal();
    };
    navigation.current = guard;
    const protect = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ''; };
    if (dirty) window.addEventListener('beforeunload', protect);
    return () => {
      navigation.current = null;
      if (dirty) window.removeEventListener('beforeunload', protect);
    };
  }, [dirty, navigation]);

  const draftName = rule?.name.trim();
  useEffect(() => {
    if (!task && !compose && !exact && !creating) {
      onCrumbs([{ label: '待装配清单' }]);
      return;
    }
    onCrumbs([
      { label: '待装配清单', go: () => {
        if (link) homeAction.current();
        else navigation.current?.(() => {
          setTask(undefined); setRule(undefined); setDirty(false); setExact(undefined);
        });
      } },
      { label: creating ? '手动创建巡检算法' : compose ? 'Agent 沟通装配' : draftName || task?.source.name || exactRule?.name || `${exact?.asset_id}@${exact?.version}` },
    ]);
  }, [task, compose, exact, exactRule, creating, draftName, navigation, onCrumbs, link]);

  function open(next: Task) {
    setExact(undefined);
    setTask(next);
    setRule(nextDraft(next.source, rules));
    setReceipt(undefined);
    setSaveError('');
    setDirty(next.origin === 'revision');
  }

  function saved(stored: Rule) {
    const nextCatalog = [...catalog.filter((r) => refKey(assetRef(r)) !== refKey(assetRef(stored))), stored];
    setCatalog(nextCatalog);
    if (task?.origin === 'revision') {
      setListState({ ...listState, revisions: revisions.filter((item) =>
        refKey(assetRef(item.source)) !== refKey(assetRef(task.source))) });
    }
    setTask({ source: stored, origin: 'draft' });
    setRule(nextDraft(stored, nextCatalog.filter((r) => r.asset_type === 'rule')));
    setReceipt(stored);
    setDirty(false);
  }

  async function save(body: Schema['RuleDraftSave']) {
    if (saveInFlight.current || leave.current?.open) return;
    saveInFlight.current = true;
    setSaving(true);
    setSaveError('');
    try {
      const stored = await ruleDrafts.save(body);
      if (refKey(assetRef(stored)) !== refKey(body.checked_ref)) {
        throw new Error('服务端保存回执与已校验引用不一致。');
      }
      if (creating && !task) onSavedNew(assetRef(stored));
      else saved(stored);
    } catch (e) {
      setSaveError(String(e));
    } finally {
      saveInFlight.current = false;
      setSaving(false);
    }
  }

  const visible = tasks.filter((row) => (filter === 'all' || row.origin === filter) &&
    matchesSearch(query, row.source.name, row.source.rule_id));
  return <>
    {compose ? <Composer adapter={adapter} questions={questions} requirement={requirement} setRequirement={setRequirement}
      onManual={() => openAssembly('manual')} /> : exact ? <div className="algorithm">
      {exactRule ? <>
        <header className="panel algorithm-heading"><div>
          <LifecycleBadge status={exactRule.lifecycle_status} />
          <div className="inspection-actions"><AssetVersionRefChip value={exact} kind="rule" />
            <p>{exactRule.description}</p></div>
        </div><div className="algorithm-actions">
          {exactRule.lifecycle_status === 'draft' && <RuleRelease key={refKey(exact)} rule={exactRule}
            signed={(value) => setCatalog((rows) => rows.map((row) => row === exactRule ? value : row))} />}
          {exactRule.lifecycle_status === 'published' && goTo && <EvaluationLink
            target={evaluationTarget('launch', { kind: 'rule', ref: exact })} open={goTo}>发起离线评测</EvaluationLink>}
          <button className="action" onClick={() => open({ source: exactRule, origin: exactRule.lifecycle_status === 'draft' ? 'draft' : 'revision' })}>以此版本创建修订</button>
        </div></header>
        <section className="panel inspection-body"><details key={refKey(exact)} className="preview">
          <summary>判定 AST · {exactRule.category_id}</summary>
          <div className="dot-grid rule-tree"><ul><AstTree node={exactRule.ast_definition.root} paths={new Set()} /></ul></div>
        </details></section>
      </> : <p role={error || !loading ? 'alert' : 'status'}>{error || (loading ? '正在核对规则版本…' : '未找到对应的精确规则版本。')}</p>}
    </div> : creating && !rule ? <ManualStart requirement={requirement} catalog={catalog} loading={loading} error={error}
      subjectRef={link?.subject} questionRef={link?.question}
      onDirty={setDirty} onAgent={() => openAssembly('agent')} onContinue={(next) => {
        setRule(next); setDirty(true);
      }} /> : rule && (task || creating) ? <>
      {receipt && <div className="algorithm-receipt"><p role="status">已保存 {receipt.rule_id}@{receipt.version}</p>
        <button type="button" className="action" onClick={() => setExact(assetRef(receipt))}>查看已保存草稿</button></div>}
      <RuleEditor source={task?.source} rule={rule} versions={rules} dirty={dirty} questions={questions}
        saving={saving} saveError={saveError}
        onEdit={(next) => { setRule(next); setDirty(true); setReceipt(undefined); setSaveError(''); }}
        onSave={(body) => void save(body)} />
    </> : <div className="algorithm">
      <AssemblyStart requirement={requirement} setRequirement={setRequirement} open={openAssembly} />
      <section className="panel task-list" aria-label="待装配任务">
      <div className="task-tools">
        <h2>待装配清单</h2>
        <div className="task-filters" aria-label="按任务来源筛选">
          {(['all', 'draft', 'revision'] as const).map((value) =>
            <button key={value} aria-pressed={filter === value} onClick={() => setListState({ ...listState, filter: value })}>
              {value === 'all' ? '全部待办' : originLabel[value]} <span>{tasks.filter((row) => value === 'all' || row.origin === value).length}</span>
            </button>)}
        </div>
        <ListSearch label="搜索待装配任务" value={query} onChange={(text) => setListState({ ...listState, query: text })} />
        <div className="algorithm-actions revision-command">
          <select aria-label="已发布规则" value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">选择已发布规则</option>
            {published.map((item) => {
              const key = refKey(assetRef(item));
              return <option key={key} value={key}>{item.name} · v{item.version}</option>;
            })}
          </select>
          <button className="action" disabled={!target} onClick={() => {
            const source = published.find((item) => refKey(assetRef(item)) === target);
            if (!source) return;
            setListState({ ...listState, revisions: [...revisions, { source, origin: 'revision' }], filter: 'revision' });
            setTarget('');
          }}><GitBranch size={14} /> 发起修订</button>
        </div>
      </div>
        {error ? <p role="alert" className="algorithm-error">{error}</p> : loading ?
          <p className="task-empty" role="status">正在读取规则资产…</p> : visible.length ?
            visible.map((row) => <article className="task-row" data-origin={row.origin} key={refKey(assetRef(row.source))}>
              <div><div className="task-name"><span className="algo-badge">{originLabel[row.origin]}</span>
                <strong>{row.source.name}</strong></div>
                <div className="task-meta"><code>{row.source.rule_id}@{row.source.version}</code>
                  <span>生命周期 · {lifecycle[row.source.lifecycle_status]}</span></div></div>
              <div className="algorithm-actions">
                {row.source.lifecycle_status === 'draft' && <button className="action" onClick={() => setExact(assetRef(row.source))}>查看草稿与签版</button>}
                <button className="action" onClick={() => open(row)}>继续装配 →</button>
              </div>
            </article>) : <p className="task-empty">暂无匹配待装配项</p>}
      </section>
    </div>}
    <dialog className="panel leave-dialog" ref={leave} aria-labelledby="leave-title"
      onClose={() => { if (!leave.current?.open) pending.current = undefined; }}>
      <h2 id="leave-title">离开规则编辑？</h2>
      <p>离开会丢弃当前编辑器中的未保存修改。</p>
      <div className="algorithm-actions">
        <button className="action" autoFocus onClick={() => leave.current?.close()}>继续编辑</button>
        <button className="action" onClick={() => {
          if (saveInFlight.current) return;
          const next = pending.current;
          pending.current = undefined;
          leave.current?.close();
          setDirty(false);
          next?.();
        }}>丢弃并离开</button>
      </div>
    </dialog>
  </>;
}
