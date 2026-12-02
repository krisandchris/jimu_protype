import type { WorkbenchLink, ExactRef, EvaluationPage } from './inspection/common';

export const routes = {
  巡检项总览: '/',
  算法工作台: '/algorithms',
  能力中心: '/capabilities',
  评测中心: '/evaluations',
  场景与发布: '/scenes',
  部署与策略: '/deployment',
  版本与影响: '/impact',
  规则试算: '/algorithms/trial',
  工程快照校验: '/capabilities/digest',
  发布校验: '/scenes/validate',
} as const;

export type Page = keyof typeof routes;
export const overviewPage = '巡检项总览';
export const diagnosticParent = {
  规则试算: '算法工作台', 工程快照校验: '能力中心', 发布校验: '场景与发布',
} as const;
export type DiagnosticPage = keyof typeof diagnosticParent;

type Destination = { page: Page; link?: WorkbenchLink };
const evaluationPaths: Record<EvaluationPage, string> = {
  rule: '/evaluations', question: '/evaluations/blocks', launch: '/evaluations/launch', datasets: '/evaluations/datasets',
};

export function workbenchHref(page: Page, link?: WorkbenchLink) {
  const query = new URLSearchParams();
  function writeRef(prefix: string, ref?: ExactRef) {
    if (!ref) return;
    query.set(prefix + 'id', ref.asset_id);
    query.set(prefix + 'version', ref.version);
    query.set(prefix + 'hash', ref.content_hash);
  }
  writeRef('', link?.ref);
  if (link?.page === '评测中心') {
    writeRef('dataset_', link.dataset);
    writeRef('report_', link.report);
    if (link.kind) query.set('kind', link.kind);
    if (link.field) query.set('field', link.field);
    return evaluationPaths[link.view ?? 'rule'] + (query.size ? '?' + query : '');
  }
  if (link?.page === '部署与策略') {
    writeRef('rule_', link.rule);
    if (link.bundle) query.set('bundle', link.bundle);
    if (link.point) {
      query.set('deployment', link.point.deployment_digest);
      query.set('policy', link.point.policy_digest);
      query.set('project', link.point.project);
      query.set('point', link.point.point);
    }
  }
  if (page === '算法工作台' && link?.page === page && (link.assembly || link.create)) {
    writeRef('subject_', link.subject);
    writeRef('question_', link.question);
    return routes[page] + '/' + (link.assembly ?? 'manual') + (query.size ? '?' + query : '');
  }
  if (link?.page === '场景与发布') {
    writeRef('report_', link.report);
    if (link.create) query.set('create', '1');
    if (link.bundle) query.set('bundle', link.bundle);
  }
  return routes[page] + (query.size ? '?' + query : '');
}

export function readWorkbenchLocation(location: Location): Destination {
  const pathname = location.pathname.replace(/\/$/, '') || '/';
  const view = (Object.keys(evaluationPaths) as EvaluationPage[]).find((key) => evaluationPaths[key] === pathname);
  const page = view ? '评测中心' : (Object.keys(routes) as Page[]).find((key) => routes[key] === pathname) ?? overviewPage;
  const query = new URLSearchParams(location.search);
  function readRef(prefix = ''): ExactRef | undefined {
    const asset_id = query.get(prefix + 'id');
    const version = query.get(prefix + 'version');
    const content_hash = query.get(prefix + 'hash');
    return asset_id && version && content_hash ? { asset_id, version, content_hash } : undefined;
  }
  if (pathname === '/algorithms/agent' || pathname === '/algorithms/manual')
    return { page: '算法工作台', link: { page: '算法工作台', assembly: pathname.endsWith('/agent') ? 'agent' : 'manual',
      subject: readRef('subject_'), question: readRef('question_') } };
  if (!query.size && (!view || view === 'rule')) return { page };
  const ref = readRef();
  switch (page) {
    case '算法工作台':
      return { page, link: { page, ref, create: query.get('create') === '1' } };
    case '场景与发布':
      return { page, link: { page, ref, bundle: query.get('bundle') ?? undefined, create: query.get('create') === '1', report: readRef('report_') } };
    case '能力中心':
      return ref ? { page, link: { page, ref } } : { page };
    case '评测中心': {
      const kind = query.get('kind');
      return { page, link: { page, view, ref, dataset: readRef('dataset_'), report: readRef('report_'),
        kind: kind === 'rule' || kind === 'question' || kind === 'subject' || kind === 'tool' ? kind : undefined,
        field: query.get('field') ?? undefined } };
    }
    case '部署与策略': {
      const deployment_digest = query.get('deployment');
      const policy_digest = query.get('policy');
      const project = query.get('project');
      const point = query.get('point');
      return { page, link: { page, ref, rule: readRef('rule_'), bundle: query.get('bundle') ?? undefined,
        point: deployment_digest && policy_digest && project && point ? { deployment_digest, policy_digest, project, point } : undefined } };
    }
    default:
      return { page };
  }
}
