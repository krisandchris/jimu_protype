import { api } from './client';
import type { components } from './schema';

export type Schema = components['schemas'];

export const corruptReportMessage = '已存评测报告损坏，需核对报告存储';

export function isAvailableReport(row: Schema['StoredEvaluation'] | Schema['CorruptEvaluationReport']): row is Schema['StoredEvaluation'] {
  return 'snapshot' in row;
}

export class ScenePublishRejected extends Error {
  constructor(readonly detail: Schema['ScenePublishConflict']['detail']) {
    super(`HTTP 409\n${JSON.stringify(detail, null, 2)}`);
  }
}

export class GroundingTermsRejected extends Error {
  constructor(readonly issues: Schema['ValidationError'][]) {
    super('定位提示词校验失败');
  }
}

async function changeCapability(body: Schema['CapabilityChange']) {
  const reply = await api.POST('/api/v1/capabilities/change', { body });
  const detail = reply.error?.detail;
  if (reply.response.status === 422 && Array.isArray(detail)) {
    const issues = detail.filter((issue) =>
      issue.loc[0] === 'body' && issue.loc[1] === 'fields' && issue.loc[2] === 'grounding_terms',
    );
    if (issues.length) throw new GroundingTermsRejected(issues);
  }
  return receive(Promise.resolve(reply));
}

async function publishScene(snapshot_json: string, evaluation_reports?: Schema['ReportSelection'][], template_ref?: Schema['AssetVersionRef']) {
  const reply = await api.POST('/api/v1/scenes/publish', { body: { snapshot_json, evaluation_reports, template_ref } });
  const detail = reply.error?.detail;
  if (reply.response.status === 409 && detail && typeof detail === 'object' && 'kind' in detail) {
    throw new ScenePublishRejected(detail);
  }
  return receive(Promise.resolve(reply));
}

async function readScene(ref: Schema['AssetVersionRef'], signal?: AbortSignal) {
  const reply = await api.POST('/api/v1/scenes/read', { body: { ref }, signal });
  const detail = reply.error?.detail;
  if (reply.response.status === 409 && detail && 'code' in detail
      && detail.code === 'release_evaluation_lock_corrupt') {
    throw new Error('已存发布评测锁损坏，需核对资产库中的签发记录。');
  }
  return receive(Promise.resolve(reply));
}

async function receive<T>(
  request: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const reply = await request;
  if (reply.data !== undefined) return reply.data;
  throw new Error(`HTTP ${reply.response.status}\n${JSON.stringify(reply.error, null, 2)}`);
}

export class OperationsUnavailable extends Error {
  constructor(readonly code: string) { super(`HTTP 503 · ${code}`); }
}

export class OperationConflict extends Error {
  constructor(readonly code: string) { super(`HTTP 409 · ${code}`); }
}

async function receiveOperation<T>(
  request: Promise<{ data?: T; error?: { detail?: unknown }; response: Response }>,
): Promise<T> {
  const reply = await request;
  if (reply.response.status === 503 && typeof reply.error?.detail === 'string') {
    throw new OperationsUnavailable(reply.error.detail);
  }
  if (reply.response.status === 409 && typeof reply.error?.detail === 'string') {
    throw new OperationConflict(reply.error.detail);
  }
  return receive(Promise.resolve(reply));
}

export const workbench = {
  gate: (snapshot_json: string) =>
    receive(api.POST('/api/v1/releases/gate', { body: { snapshot_json } })),
  hash: (asset_json: string) => receive(api.POST('/api/v1/assets/hash', { body: { asset_json } })),
  trials: (body: Schema['Trial'] | Schema['DraftTrial']) => receive(api.POST('/api/v1/rules/trials', { body })),
  evaluate: (body: Schema['FactTrial']) => receive(api.POST('/api/v1/rules/evaluate', { body })),
  compile: (body: Schema['Build']) => receive(api.POST('/api/v1/bundles/compile', { body })),
  bind: (body: Schema['Bind']) => receive(api.POST('/api/v1/deployments/bind', { body })),
  disposition: (body: Schema['DispatchPolicy']) =>
    receive(api.POST('/api/v1/deployments/disposition', { body })),
  diff: (body: Schema['Compare']) => receive(api.POST('/api/v1/assets/diff', { body })),
  checkSwitch: (body: Schema['RevisionSwitch']) =>
    receive(api.POST('/api/v1/assets/check-switch', { body })),
};

export const ruleDrafts = {
  releasePlan: (ref: Schema['AssetVersionRef']) =>
    receive(api.POST('/api/v1/rules/release-plan', { body: { ref } })),
  release: (body: Schema['RuleReleaseConfirmation']) =>
    receive(api.POST('/api/v1/rules/release', { body })),
  trial: (body: Schema['DraftObservationTrial']) =>
    receive(api.POST('/api/v1/rules/observation-trials', { body })),
  check: (body: Schema['RuleDraftInput']) =>
    receive(api.POST('/api/v1/rules/drafts/check', { body })),
  save: (body: Schema['RuleDraftSave']) =>
    receive(api.POST('/api/v1/rules/drafts/save', { body })),
};

export const capabilities = {
  list: () => receive(api.GET('/api/v1/capabilities')),
  createQuestion: (body: Schema['CreateObservationQuestion']) =>
    receive(api.POST('/api/v1/capabilities/observation-questions', { body })),
  observationPreview: (body: Schema['ObservationPreviewInput'], signal: AbortSignal) =>
    receive(api.POST('/api/v1/capabilities/observation-preview', { body, signal })),
  newObservationPreview: (body: Schema['ObservationQuestionV1'], signal: AbortSignal) =>
    receive(api.POST('/api/v1/capabilities/new-observation-preview', { body, signal })),
  historicalGrounding: (ref: Schema['AssetVersionRef'], signal: AbortSignal) =>
    receive(api.GET('/api/v1/capabilities/subject-grounding', { params: { query: ref }, signal })),
  change: changeCapability,
  remove: (body: Schema['CapabilityKey']) =>
    receive(api.POST('/api/v1/capabilities/delete', { body })),
};

async function readStoredEvaluation({ asset_id, version, content_hash }: Schema['AssetVersionRef']) {
  const reply = await api.GET('/api/v1/evaluation-reports/{report_id}', {
    params: { path: { report_id: asset_id }, query: { version, content_hash } },
  });
  const detail = reply.error?.detail;
  if (reply.response.status === 409 && typeof detail === 'object' && detail
      && 'code' in detail && detail.code === 'evaluation_report_corrupt') {
    const ref = detail.report_ref;
    throw new Error(`${corruptReportMessage}。\n${ref.asset_id}@${ref.version} · ${ref.content_hash}`);
  }
  return receive(Promise.resolve(reply));
}

export const evaluations = {
  replays: () => receive(api.GET('/api/v1/evaluations/rule-replays')),
  replay: (body: Schema['EvaluationRescore']) =>
    receive(api.POST('/api/v1/evaluations/rule-replays', { body })),
  inputs: (kind: Schema['EvaluationSelection']['kind']) =>
    receive(api.GET('/api/v1/evaluation-inputs', { params: { query: { kind } } })),
  reports: (kind: Schema['EvaluationSelection']['kind']) =>
    receive(api.GET('/api/v1/evaluation-reports', { params: { query: { kind } } })),
  read: readStoredEvaluation,
  rescore: (body: Schema['EvaluationRescore']) =>
    receive(api.POST('/api/v1/evaluation-reports', { body })),
  datasets: () => receive(api.GET('/api/v1/evaluation-datasets')),
};

export const scenes = {
  list: () => receive(api.GET('/api/v1/scenes')),
  drafts: () => receive(api.GET('/api/v1/scenes/drafts')),
  register: (body: Schema['SceneRegistration']) =>
    receive(api.POST('/api/v1/scenes/drafts', { body })),
  candidate: (body: Schema['SceneSelection']) =>
    receive(api.POST('/api/v1/scenes/candidate', { body })),
  gate: (snapshot_json: string, evaluation_reports?: Schema['ReportSelection'][], template_ref?: Schema['AssetVersionRef']) =>
    receive(api.POST('/api/v1/scenes/gate', { body: { snapshot_json, evaluation_reports, template_ref } })),
  publish: publishScene,
  read: readScene,
  compiledPreview: (body: Schema['SceneCompiledIdentity'], signal: AbortSignal) =>
    receive(api.POST('/api/v1/scenes/compiled-preview', { body, signal })),
  simulateObservation: (body: Schema['SceneSimulationInput'], signal: AbortSignal) =>
    receive(api.POST('/api/v1/scenes/observation-simulation', { body, signal })),
  compile: (ref: Schema['AssetVersionRef']) =>
    receive(api.POST('/api/v1/scenes/compile', { body: { ref } })),
};

export const questionInputs = {
  historicalDraft: (body: Schema['HistoricalDraftInput'], signal: AbortSignal) =>
    receive(api.POST('/api/v1/capabilities/n04/historical-draft', { body, signal })),
  scenes: (ref: Schema['AssetVersionRef'], signal: AbortSignal) =>
    receive(api.POST('/api/v1/capabilities/n04/scenes', { body: { ref }, signal })),
  single: (body: Schema['SingleQuestionInput'], signal: AbortSignal) =>
    receive(api.POST('/api/v1/capabilities/n04/single', { body, signal })),
  archiveSources: (ref: Schema['AssetVersionRef'], signal: AbortSignal) =>
    receive(api.POST('/api/v1/capabilities/n04/archive-sources', { body: { ref }, signal })),
  frames: (body: Schema['QuestionArchiveScope'], signal: AbortSignal) =>
    receive(api.POST('/api/v1/capabilities/n04/frames', { body, signal })),
  archive: (body: Schema['QuestionArchiveRead'], signal: AbortSignal) =>
    receive(api.POST('/api/v1/capabilities/n04/archive', { body, signal })),
};

export const inspection = {
  overview: () => receive(api.GET('/api/v1/inspection/overview')),
  versions: (signal?: AbortSignal) => receive(api.GET('/api/v1/inspection/versions', { signal })),
  impact: (body: Schema['InspectionCompare'], signal: AbortSignal) =>
    receive(api.POST('/api/v1/inspection/impact', { body, signal })),
};

export const operations = {
  list: (signal?: AbortSignal) => receive(api.GET('/api/v1/operations', { signal })),
  bind: (body: Schema['InstallRequest']) =>
    receiveOperation(api.POST('/api/v1/operations/bind', { body })),
  registerPolicy: (body: Schema['PolicyRegistration']) =>
    receiveOperation(api.PUT('/api/v1/operations/policy', { body })),
  save: (body: Schema['PointUpdate']) =>
    receiveOperation(api.PUT('/api/v1/operations/point', { body })),
  feedback: (body: Schema['FeedbackRequest'], signal: AbortSignal) =>
    receiveOperation(api.POST('/api/v1/operations/feedback', { body, signal })),
  observationArchive: (body: Schema['ObservationArchiveRequest'], signal: AbortSignal) =>
    receive(api.POST('/api/v1/operations/feedback/n04', { body, signal })),
};
export type CatalogAsset = Awaited<ReturnType<typeof capabilities.list>>[number];
export type Block = Exclude<CatalogAsset, { asset_type: 'rule' }>;
export function assetRef(asset: CatalogAsset): Schema['AssetVersionRef'] {
  const asset_id =
    asset.asset_type === 'subject'
      ? asset.subject_id
      : asset.asset_type === 'question'
        ? asset.question_id
        : asset.asset_type === 'tool'
          ? asset.tool_id
          : asset.rule_id;
  return { asset_id, version: asset.version, content_hash: asset.content_hash };
}
