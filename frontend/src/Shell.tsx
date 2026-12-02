import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { MouseEvent } from 'react';
import { Blocks, ChevronDown, FlaskConical, GitCompareArrows, House, Menu, PanelLeftClose,
  PanelLeftOpen, Rocket, Server, Workflow, X } from 'lucide-react';
import { sections, Workbench } from './Workbench';
import { CapabilityCenter } from './capabilities/Center';
import { Algorithm } from './algorithm/Algorithm';
import type { AlgorithmListState, NavigateGuard } from './algorithm/Algorithm';
import { Evaluation } from './validation/Evaluation';
import { Scenes, useSceneDraftWorkspace } from './validation/Scenes';
import { Deployment } from './inspection/Deployment';
import { Impact } from './inspection/Impact';
import { Overview } from './inspection/Overview';
import type { OverviewState } from './inspection/Overview';
import { PipelineHelp } from './inspection/common';
import type { EvaluationPage, WorkbenchLink } from './inspection/common';
import { TopBar } from './TopBar';
import type { Crumb } from './TopBar';
import { diagnosticParent, overviewPage, readWorkbenchLocation, workbenchHref } from './workbenchRoutes';
import type { DiagnosticPage, Page } from './workbenchRoutes';

const groups = [
  { name: '业务工作台', items: [{ page: '巡检项总览', icon: House }, { page: '算法工作台', icon: Workflow }] },
  { name: '资产与验证', items: [{ page: '能力中心', icon: Blocks }, { page: '评测中心', icon: FlaskConical }] },
  { name: '交付与治理', items: [{ page: '场景与发布', icon: Rocket }, { page: '部署与策略', icon: Server }, { page: '版本与影响', icon: GitCompareArrows }] },
] as const;
const diagnostics = Object.keys(diagnosticParent) as DiagnosticPage[];

type Entry = { index: number; origin?: Page; overview?: OverviewState; sceneQuery?: string };
const historyKey = 'jimuWorkbench';
function entry(): Entry | undefined { return window.history.state?.[historyKey]; }
const narrowScreen = '(max-width: 760px)';

export function Shell() {
  const [{ page, link }, setDestination] = useState(() => readWorkbenchLocation(window.location));
  const [origin, setOrigin] = useState<Page | undefined>(() => entry()?.origin);
  const [sceneQuery, setSceneQuery] = useState(() => entry()?.sceneQuery ?? '');
  const sceneDraftWorkspace = useSceneDraftWorkspace();
  const [evaluationSearches, setEvaluationSearches] = useState<Partial<Record<EvaluationPage, string>>>({});
  const [requirement, setRequirement] = useState(() => sessionStorage.getItem('jimu.assembly.requirement') ?? '');
  const [algorithmList, setAlgorithmList] = useState<AlgorithmListState>({ query: '', filter: 'all', revisions: [] });
  const [focusOverview, setFocusOverview] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [drawerMode, setDrawerMode] = useState(() => window.matchMedia?.(narrowScreen).matches ?? false);
  const [folded, setFolded] = useState<string[]>([]);
  const [crumbs, setCrumbs] = useState<Crumb[]>([]);
  const [home, setHome] = useState(0);
  const [impactVisited, setImpactVisited] = useState(page === '版本与影响');
  const [impactContext, setImpactContext] = useState<{ mode: string; title?: string; reset: () => void }>();
  const drawer = useRef<HTMLDialogElement>(null);
  const content = useRef<HTMLElement>(null);
  const navigation = useRef<NavigateGuard | null>(null);
  const activeEntry = useRef<Entry>(entry() ?? { index: 0 });
  const heading = useRef<HTMLHeadingElement>(null);
  const focusHeading = useRef(entry()?.origin === overviewPage);
  const activeHref = useRef(window.location.pathname + window.location.search);
  const pendingPop = useRef<{ index: number; approve?: () => void } | null>(null);
  const scroll = useRef(new Map<number, number>());
  const section = sections.find((item) => item === page);
  const parent = section ? diagnosticParent[section] : page;
  const diagnostic = diagnostics.find((item) => diagnosticParent[item] === page);
  const overviewEntryIndex = activeEntry.current.index;

  function writeEntry(next: Entry, href?: string) {
    history.replaceState({ ...history.state, [historyKey]: next }, '', href);
    activeEntry.current = next;
  }

  function saveOverview(index: number, change: OverviewState) {
    const current = activeEntry.current;
    if (current.index !== index || entry()?.index !== index) return;
    writeEntry({ ...current, overview: { ...current.overview, ...change } });
  }

  function updateSceneQuery(value: string) {
    setSceneQuery(value);
    writeEntry({ ...activeEntry.current, sceneQuery: value });
  }

  function show(destination: ReturnType<typeof readWorkbenchLocation>, nextEntry: Entry, returningToOverview = false) {
    setDestination(destination);
    setCrumbs([]);
    setOrigin(nextEntry.origin);
    setSceneQuery(nextEntry.sceneQuery ?? '');
    setFocusOverview(returningToOverview);
    focusHeading.current = returningToOverview || nextEntry.origin === overviewPage || destination.page === '算法工作台' || destination.page === '评测中心';
    if (destination.page === '版本与影响') setImpactVisited(true);
    setHome((revision) => revision + 1);
    drawer.current?.close();
  }

  useEffect(() => {
    const media = window.matchMedia?.(narrowScreen);
    if (!media) return;
    const resize = (event: MediaQueryListEvent) => {
      if (!event.matches) drawer.current?.close();
      setDrawerMode(event.matches);
    };
    media.addEventListener('change', resize);
    return () => media.removeEventListener('change', resize);
  }, []);

  useEffect(() => {
    const history = window.history;
    const scrollRestoration = history.scrollRestoration;
    history.scrollRestoration = 'manual';
    writeEntry(activeEntry.current);
    const pop = () => {
      const next = entry();
      if (!next) return;
      const current = activeEntry.current;
      if (pendingPop.current?.index === next.index) {
        const approve = pendingPop.current.approve;
        pendingPop.current = null;
        approve?.();
        return;
      }
      const apply = () => {
        scroll.current.set(current.index, content.current?.scrollTop ?? 0);
        activeEntry.current = next;
        activeHref.current = window.location.pathname + window.location.search;
        const destination = readWorkbenchLocation(window.location);
        show(destination, next, destination.page === overviewPage && current.origin === overviewPage);
      };
      if (navigation.current && next.index !== current.index) {
        const delta = current.index - next.index;
        pendingPop.current = { index: current.index, approve: () => {
          navigation.current?.(() => {
            pendingPop.current = { index: next.index, approve: apply };
            history.go(-delta);
          });
        } };
        history.go(delta);
      } else {
        apply();
      }
    };
    window.addEventListener('popstate', pop);
    return () => {
      window.removeEventListener('popstate', pop);
      history.scrollRestoration = scrollRestoration;
    };
  }, []);

  useLayoutEffect(() => {
    if (content.current) content.current.scrollTop = scroll.current.get(activeEntry.current.index) ?? 0;
    if (focusHeading.current) {
      focusHeading.current = false;
      heading.current?.focus({ preventScroll: true });
    }
  }, [home]);

  function navigate(next: Page, target?: WorkbenchLink) {
    const href = workbenchHref(next, target);
    if (next === page && !link && !target && next !== '能力中心' && next !== '场景与发布') {
      drawer.current?.close();
      return;
    }
    const transition = () => {
      const current = activeEntry.current;
      if (href !== activeHref.current) {
        scroll.current.set(current.index, content.current?.scrollTop ?? 0);
        const fromSceneList = target?.page === '场景与发布' && target.ref &&
          page === next && activeHref.current === workbenchHref('场景与发布');
        const fromEvaluation = page === '评测中心' && target?.page === '评测中心'
          && (target.view === 'launch' || !!target.report || !!target.dataset);
        const nextOrigin = target && (page !== next || fromSceneList || fromEvaluation) ? page : undefined;
        const state = { index: current.index + 1, origin: nextOrigin };
        scroll.current.delete(state.index);
        history.pushState({ [historyKey]: state }, '', href);
        activeEntry.current = state;
        activeHref.current = href;
        show({ page: next, link: target }, state);
      } else if (next === '场景与发布' && crumbs.length > 1 && crumbs[0]?.go) {
        crumbs[0].go();
        drawer.current?.close();
      } else {
        show({ page: next, link: target }, current);
      }
    };
    if (navigation.current) navigation.current(transition);
    else transition();
  }

  function open(target: WorkbenchLink, event?: MouseEvent<HTMLAnchorElement>) {
    if (event && (event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey)) return;
    event?.preventDefault();
    navigate(target.page, target);
  }

  const sceneDetail = link?.page === '场景与发布' && !!link.ref;
  function returnToSceneList() {
    const current = activeEntry.current;
    if (current.origin === '场景与发布' && current.index > 0) {
      history.back();
      return;
    }
    const href = workbenchHref('场景与发布');
    const state = { index: current.index };
    writeEntry(state, href);
    scroll.current.delete(state.index);
    activeHref.current = href;
    show({ page: '场景与发布' }, state);
  }

  const moduleHome = () => sceneDetail ? returnToSceneList() : navigate(parent);
  function showSavedRule(ref: NonNullable<WorkbenchLink['ref']>) {
    const target = { page: '算法工作台', ref } as const;
    const href = workbenchHref(target.page, target);
    const state = activeEntry.current;
    writeEntry(state, href);
    scroll.current.delete(state.index);
    activeHref.current = href;
    show({ page: target.page, link: target }, state);
  }
  function rememberCapability(ref?: WorkbenchLink['ref']) {
    const href = workbenchHref('能力中心', ref ? { page: '能力中心', ref } : undefined);
    writeEntry(activeEntry.current, href);
    activeHref.current = href;
  }
  const originBack = origin && (origin !== page || page === '评测中心') ? {
    label: origin,
    go: () => {
      if (activeEntry.current.index > 0) history.back();
      else navigate(origin);
    },
  } : undefined;
  const activeImpact = page === '版本与影响' ? impactContext : undefined;
  const localCrumbs = activeImpact
    ? [{ label: activeImpact.mode, go: activeImpact.reset }, ...(activeImpact.title ? [{ label: activeImpact.title }] : [])]
    : page === '算法工作台' && crumbs.length === 1 ? [] : crumbs;
  const current = localCrumbs.at(-1);
  const fallback = link ? { label: link.ref ? `${link.ref.asset_id}@${link.ref.version}` :
    link.page === '算法工作台' && (link.assembly || link.create)
      ? link.assembly === 'agent' ? 'Agent 沟通装配' : '手动创建巡检算法'
      : page } : undefined;
  const detail = current ?? fallback;
  const title = detail?.label ?? (page === '算法工作台' ? '算法工作台 · 待装配清单' : page);
  const ancestors: Crumb[] = [
    ...(page === overviewPage ? [] : [{ label: '工作台', go: () => navigate(overviewPage) }]),
    ...(section ? [{ label: parent, go: moduleHome }] : []),
    ...(detail && detail.label !== page ? [{ label: page, go: activeImpact?.reset ?? moduleHome }, ...localCrumbs.slice(0, -1)] : []),
  ];
  const contextualBack = localCrumbs.slice(0, -1).reverse().find((crumb) => crumb.go);
  const back = originBack ?? (sceneDetail ? { label: '场景列表', go: returnToSceneList }
    : section || link || contextualBack ? contextualBack ?? { label: parent, go: moduleHome } : undefined);

  const rail = <>
    <div className="identity">
      <span className="brandmark" aria-hidden="true">JM</span>
      <div><strong>JIMU 算法平台</strong><small>精密巡检配置工作台</small></div>
      <button type="button" className="rail-toggle"
        onClick={() => drawerMode ? drawer.current?.close() : setCollapsed(!collapsed)}
        aria-label={drawerMode ? '关闭主导航' : collapsed ? '展开侧栏' : '折叠侧栏'}
        aria-expanded={drawerMode ? undefined : !collapsed}>
        {drawerMode ? <X /> : collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
      </button>
    </div>
    <nav aria-label="主导航">
      {groups.map((group) => <section key={group.name}>
        <button type="button" className="group-name" aria-expanded={!folded.includes(group.name)}
          onClick={() => setFolded((items) => items.includes(group.name)
            ? items.filter((name) => name !== group.name) : [...items, group.name])}>
          {group.name}<ChevronDown size={12} aria-hidden="true" />
        </button>
        {((collapsed && !drawerMode) || !folded.includes(group.name)) && group.items.map(({ page: item, icon: Icon }) =>
          <button type="button" className="nav-item" key={item} aria-label={item} title={item}
            aria-current={item === parent ? 'page' : undefined} onClick={() => sceneDetail && item === '场景与发布' ? returnToSceneList() : navigate(item)}>
            <Icon size={17} aria-hidden="true" /><span>{item}</span>
          </button>
        )}
      </section>)}
    </nav>
  </>;

  return <div className={`shell${collapsed && !drawerMode ? ' narrow' : ''}`}>
    {drawerMode ? <dialog className="rail-drawer" ref={drawer} aria-label="工作台导航"><div className="rail">{rail}</div></dialog>
      : <aside className="rail">{rail}</aside>}
    <div className="workbench-main">
      <TopBar title={title} ancestors={ancestors} back={back} titleRef={heading}>
        {diagnostic && <button type="button" className="soft-btn" onClick={() => navigate(diagnostic)}>{diagnostic}</button>}
        {page === '部署与策略' && <PipelineHelp />}
        {drawerMode && <button type="button" className="soft-btn mobile-menu" onClick={() => drawer.current?.showModal()}>
          <Menu size={16} aria-hidden="true" />主导航
        </button>}
      </TopBar>
      <main ref={content} className="workbench-content">
        {page === '能力中心' && <CapabilityCenter key={home} onCrumbs={setCrumbs}
          initialRef={link?.page === page ? link.ref : undefined} remember={rememberCapability} open={open} />}
        {page === overviewPage && <Overview key={home} open={open} saved={activeEntry.current.overview}
          save={(change) => saveOverview(overviewEntryIndex, change)} restoreFocus={focusOverview} />}
        {page === '算法工作台' && <Algorithm key={home} onCrumbs={setCrumbs} navigation={navigation} link={link?.page === page ? link : undefined}
          openAssembly={(assembly) => navigate(page, { page, assembly })}
          onHome={() => navigate(page)} onSavedNew={showSavedRule} goTo={open}
          listState={algorithmList} setListState={setAlgorithmList}
          requirement={requirement} setRequirement={(value) => {
            sessionStorage.setItem('jimu.assembly.requirement', value);
            setRequirement(value);
          }} />}
        {page === '评测中心' && <Evaluation key={home} onCrumbs={setCrumbs} link={link?.page === page ? link : undefined} open={open}
          searches={evaluationSearches} setSearch={(view, value) => setEvaluationSearches((current) => ({ ...current, [view]: value }))} />}
        {page === '场景与发布' && <Scenes onCrumbs={setCrumbs} link={link?.page === page ? link : undefined}
          query={sceneQuery} onQuery={updateSceneQuery} open={open} onList={returnToSceneList} workspace={sceneDraftWorkspace} />}
        {page === '部署与策略' && <Deployment key={home} link={link?.page === page ? link : undefined} open={open} />}
        {impactVisited && <div hidden={page !== '版本与影响'}><Impact active={page === '版本与影响'} open={open} onContext={setImpactContext} /></div>}
        <div hidden={!section}><Workbench page={section ?? '发布校验'} /></div>
      </main>
    </div>
  </div>;
}
