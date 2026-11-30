import { useRef, useState } from 'react';
import {
  Blocks,
  ChevronDown,
  ChevronRight,
  FlaskConical,
  GitCompareArrows,
  Hexagon,
  House,
  PanelLeftClose,
  PanelLeftOpen,
  Rocket,
  ScanLine,
  Server,
  ShieldCheck,
  Workflow,
} from 'lucide-react';
import { sections, Workbench } from './Workbench';
import type { Section } from './Workbench';
import { CapabilityCenter } from './capabilities/Center';
import type { Crumb } from './capabilities/Center';

import { Algorithm } from './algorithm/Algorithm';
import type { NavigateGuard } from './algorithm/Algorithm';
import { Evaluation } from './validation/Evaluation';
import { Scenes } from './validation/Scenes';
import { Deployment } from './inspection/Deployment';
import { Impact } from './inspection/Impact';
import { Overview } from './inspection/Overview';
import type { WorkbenchLink } from './inspection/common';

type Page = Section | WorkbenchLink['page'] | '能力中心' | '巡检项总览' | '版本与影响';
const groups = [
  {
    name: '业务工作台',
    items: [
      { page: '巡检项总览', icon: House },
      { page: '算法工作台', icon: Workflow },
      { page: '规则试算', icon: FlaskConical },
      { page: '资产摘要', icon: ScanLine },
    ],
  },
  {
    name: '资产与验证',
    items: [
      { page: '能力中心', icon: Blocks },
      { page: '评测中心', icon: FlaskConical },
      { page: '发布校验', icon: ShieldCheck },
    ],
  },
  {
    name: '交付与治理',
    items: [
      { page: '场景与发布', icon: Rocket },
      { page: '部署与策略', icon: Server },
      { page: '版本与影响', icon: GitCompareArrows },
    ],
  },
] as const;
export function Shell() {
  const [page, setPage] = useState<Page>('巡检项总览');
  const [collapsed, setCollapsed] = useState(false);
  const [folded, setFolded] = useState<string[]>([]);
  const [crumbs, setCrumbs] = useState<Crumb[]>([]);
  const [home, setHome] = useState(0);
  const [link, setLink] = useState<WorkbenchLink>();
  const [origin, setOrigin] = useState<'巡检项总览' | '版本与影响'>();
  const [impactVisited, setImpactVisited] = useState(false);
  const navigation = useRef<NavigateGuard | null>(null);
  const group = groups.find((g) => g.items.some((i) => i.page === page))!;
  const section = sections.find((item) => item === page);
  function navigate(next: Page, target?: WorkbenchLink) {
    if (next === page && next !== '能力中心' && !target) {
      if (next === '场景与发布') crumbs[0]?.go?.();
      return;
    }
    const transition = () => {
      setPage(next);
      setCrumbs([]);
      setLink(target);
      setOrigin(target ? page === '巡检项总览' || page === '版本与影响' ? page : origin : undefined);
      if (next === '版本与影响') setImpactVisited(true);
      if (next === '能力中心') setHome((v) => v + 1);
    };
    if (navigation.current) navigation.current(transition);
    else transition();
  }
  function open(target: WorkbenchLink) { navigate(target.page, target); }
  return (
    <div className={'shell' + (collapsed ? ' narrow' : '')}>
      <aside className="rail">
        <div className="identity">
          <span className="brandmark" aria-hidden="true">
            JM
          </span>
          <div>
            <strong>JIMU 算法平台</strong>
            <small>精密巡检配置工作台</small>
          </div>
          <button
            className="rail-toggle"
            onClick={() => setCollapsed(!collapsed)}
            aria-label={collapsed ? '展开侧栏' : '折叠侧栏'}
            aria-expanded={!collapsed}
          >
            {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
          </button>
        </div>
        <nav aria-label="主导航">
          {groups.map((g) => (
            <section key={g.name}>
              <button
                className="group-name"
                onClick={() =>
                  setFolded((v) =>
                    v.includes(g.name) ? v.filter((x) => x !== g.name) : [...v, g.name],
                  )
                }
                aria-expanded={!folded.includes(g.name)}
              >
                {g.name}
                <ChevronDown size={12} />
              </button>
              {(collapsed || !folded.includes(g.name)) &&
                g.items.map((i) => (
                  <button
                    className="nav-item"
                    key={i.page}
                    aria-label={i.page}
                    title={i.page}
                    aria-current={i.page === page ? 'page' : undefined}
                    onClick={() => navigate(i.page)}
                  >
                    <i.icon size={17} />
                    <span>{i.page}</span>
                  </button>
                ))}
            </section>
          ))}
        </nav>
      </aside>
      <main>
        <nav className="crumbbar" aria-label="面包屑">
          <Hexagon size={16} />
          <button onClick={() => navigate('巡检项总览')}>工作台</button>
          {origin && <span className="crumb-part"><ChevronRight /><button onClick={() => navigate(origin)}>{origin}</button></span>}
          <ChevronRight />
          <button onClick={() => navigate(group.items[0].page)}>{group.name}</button>
          <ChevronRight />
          <button
            onClick={() => navigate(page)}
            aria-current={!crumbs.length ? 'page' : undefined}
          >
            {page}
          </button>
          {crumbs.map((c, i) => (
              <span className="crumb-part" key={i}>
                <ChevronRight />
                {c.go ? (
                  <button onClick={c.go}>{c.label}</button>
                ) : (
                  <strong aria-current="page">{c.label}</strong>
                )}
              </span>
            ))}
        </nav>
        {page === '能力中心' && <CapabilityCenter key={home} onCrumbs={setCrumbs} />}
        <div hidden={page !== '巡检项总览'}><Overview open={open} active={page === '巡检项总览'} /></div>
        {page === '算法工作台' && <Algorithm onCrumbs={setCrumbs} navigation={navigation} link={link?.page === page ? link : undefined} />}
        {page === '评测中心' && <Evaluation onCrumbs={setCrumbs} link={link?.page === page ? link : undefined} />}
        {page === '场景与发布' && <Scenes onCrumbs={setCrumbs} link={link?.page === page ? link : undefined} open={open} />}
        {page === '部署与策略' && <Deployment key={JSON.stringify(link)} link={link?.page === page ? link : undefined} open={open} />}
        {impactVisited && <div hidden={page !== '版本与影响'}><Impact open={open} /></div>}
        <div hidden={!section}>
          <Workbench page={section ?? '发布校验'} />
        </div>
      </main>
    </div>
  );
}
