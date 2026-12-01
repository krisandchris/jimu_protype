import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Link2, Save } from 'lucide-react';
import { OperationConflict, operations, OperationsUnavailable, scenes } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { refKey } from '../algorithm/ast';
import { AssetVersionRefChip } from '../components';
import { EvaluationLink, evaluationTarget } from '../validation/evaluationLinks';
import type { OpenLink } from '../validation/evaluationLinks';
import { Diagnostic, Table } from './common';
import type { ExactRef, WorkbenchLink } from './common';
import { ObservationArchive } from './ObservationArchive';

type Install = Schema['InstallReceipt'];
type Point = Schema['PointRecord'];
type Policy = Schema['PolicyReceipt'];
type Unknown = Policy['unknown_policy'];

const unknownText: Record<Unknown, string> = { manual_review: '人工复核', silent_log: '仅留痕', recapture: '二次抓拍' };
const alerts = { high: '高', medium: '中', low: '低' } as const;
const feedbackText = {
  coverage_missing: '缺少完整窗口覆盖证明', source_missing: '现场回流未接入',
  partial: '仅可报告已核验记录，覆盖或归档存在缺口', zero: '完整覆盖窗口内没有事件', verified: '完整覆盖且已有可核验档案',
};
const policyStatusText: Record<Install['policy_status'], string> = {
  registered: '处置策略已登记', not_registered: '处置策略未登记',
  not_applicable: '绑定拒绝，处置策略不适用', registration_failed: '处置策略登记失败',
  storage_unavailable: '处置策略库不可用',
};
const launchStatusText: Record<Install['launch_status'], string> = {
  recorded: '上线评测回执已锁定', missing: '历史绑定缺上线评测回执',
  unavailable: '上线评测回执不可读取', not_applicable: '绑定拒绝，评测回执不适用',
};
const protocolText = { object_rule_matching: '对象规则评分', legacy_jev: '旧 JEV 比较' };

const pointKey = (point: Pick<Point, 'deployment_digest' | 'project' | 'point'>) => JSON.stringify([point.deployment_digest, point.project, point.point]);
const attemptKey = (row: Install) => JSON.stringify([row.trace.binding.attempt_digest, row.policy?.policy_digest]);
const boundIdentity = ({ trace: { binding: { outcome } } }: Install) => 'deployment_digest' in outcome ? outcome.deployment_digest : undefined;
const dateFormat = new Intl.DateTimeFormat('zh-CN', { timeZone: 'UTC', dateStyle: 'medium', timeStyle: 'medium' });

function UnknownSelect({ name, initial }: { name: string; initial?: Unknown }) {
  return <select name={name} defaultValue={initial ?? ''} required>
    {!initial && <option value="">请选择处置动作</option>}
    {Object.entries(unknownText).map(([value, label]) =>
    <option key={value} value={value}>{label}</option>)}</select>;
}

function RuntimeFeedback({ policy, points, catalog, open }: { policy?: Policy; points: Point[]; catalog?: Schema['OperationsCatalog']; open: OpenLink }) {
  const [data, setData] = useState<Schema['Feedback']>();
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const [companion, setCompanion] = useState('');
  const deployment = policy?.deployment.deployment_digest;
  const companions = new Map((catalog?.attempts ?? []).flatMap((row) => {
    const other = row.policy?.deployment.deployment_digest;
    if (!other || other === deployment || !catalog?.points.some((point) => point.deployment_digest === other)) return [];
    const ref = row.trace.build.release_ref;
    return [[other, `${ref.asset_id}@${ref.version} · ${other.slice(-10)}`] as const];
  }));
  const additional = companions.has(companion) ? companion : '';
  const scope = JSON.stringify([deployment, additional].filter(Boolean).sort());
  useEffect(() => {
    if (!deployment || !catalog?.feedback_index_configured) return;
    const controller = new AbortController();
    setData(undefined);
    setError('');
    void operations.feedback({ deployment_digest: deployment, additional_deployments: additional ? [additional] : [] }, controller.signal).then((result) => {
      if (controller.signal.aborted) return;
      if (JSON.stringify(result.deployment_digests) !== scope ||
        result.points.some((point) => !result.deployment_digests.includes(point.deployment_digest))) {
        throw new Error('回流回执的部署身份不一致。');
      }
      setData(result);
    }).catch((err: unknown) => {
      if (controller.signal.aborted) return;
      setError(err instanceof OperationsUnavailable
        ? `回流索引不可用 · ${err.code === 'execution_index_duplicate_json_members' ? '存在重复 JSON 成员' : '无法读取或索引校验失败'}（${err.code}）`
        : String(err));
    });
    return () => controller.abort();
  }, [deployment, additional, scope, catalog?.feedback_index_configured, retry]);
  const current = data && JSON.stringify(data.deployment_digests) === scope ? data : undefined;
  const records = current?.points ?? [];
  const totals = current?.totals;
  const builds = new Map(catalog?.attempts.flatMap((attempt) => {
    const digest = boundIdentity(attempt);
    return digest ? [[digest, attempt.trace.build] as const] : [];
  }));
  return <section className="panel inspection-body runtime-feedback">
    <h2>运行态效果回流（近 7 日）</h2>
    {!catalog && <p role="status">正在读取回流配置…</p>}
    {catalog && !catalog.feedback_index_configured && <p>现场回流未接入</p>}
    {catalog?.feedback_index_configured && !deployment && <p>选择成功绑定后可查看该部署配置点位的执行归档。</p>}
    {catalog?.feedback_index_configured && deployment && !points.length && <p>该部署暂无已配置点位。</p>}
    {catalog?.feedback_index_configured && deployment && !!companions.size && <label>合并查看另一精确部署
      <select value={additional} onChange={(event) => { setCompanion(event.target.value); setError(''); setData(undefined); }}>
        <option value="">仅当前部署</option>
        {[...companions].map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
    </label>}
    {error && <div className="inspection-actions"><p role="alert" className="validation-error">{error}</p>
      <button type="button" className="soft-btn" onClick={() => setRetry(retry + 1)}>重试回流核对</button></div>}
    {catalog?.feedback_index_configured && current && !current.source && <p>现场回流未接入</p>}
    {catalog?.feedback_index_configured && !error && current?.source && <>
      <p>{dateFormat.format(new Date(current.start))} 至 {dateFormat.format(new Date(current.end))} UTC · 起点含、终点不含</p>
      <p>{current.origin === 'controlled' ? '受控只读索引（工程验证）' : '现场只读索引'} · {current.source}</p>
      {totals && records.length > 0 && <div className="inspection-runtime-kpis">
        <div><p>已核验执行档案</p><strong>{totals.verified_executions ?? '—'}</strong></div>
        <div><p>规划规则评估</p><strong>{totals.rule_evaluations ?? '—'}</strong></div>
        <div><p>N06 JEV 违规目标</p><strong>{totals.jev_violation_targets ?? '—'}</strong></div>
        <div><p>AST 无法判断</p><strong>{totals.ast_unknown ?? '—'}</strong></div>
      </div>}
      <p>按所选部署的登记点位汇总。缺口用 — 表示。实际告警投递未接入。</p>
      {records.map((row) => <details key={pointKey(row)} className="inspection-feedback-point">
        <summary>{row.project} / {row.point} · {feedbackText[row.status]}{additional ? ` · ${row.deployment_digest.slice(-10)}` : ''}</summary>
        {additional && <p>部署 <code>{row.deployment_digest}</code></p>}
        <p>{row.covered ? '七日窗口覆盖完整' : '七日窗口覆盖不足'}</p>
        {builds.has(row.deployment_digest) && <EvaluationLink
          target={{ page: '场景与发布', ref: builds.get(row.deployment_digest)?.release_ref, bundle: builds.get(row.deployment_digest)?.bundle_digest ?? undefined }}
          open={open}>查看此部署的场景与编译交接</EvaluationLink>}
        {(row.records.length > 0 || row.status === 'zero') && <p>可核验执行档案 {row.records.length} 条</p>}
        {row.records.map((execution) => <div key={execution.execution_id}>
          <p><code>{execution.execution_id}</code> · {execution.occurred_at} · {execution.protocol ? protocolText[execution.protocol] : '协议不可核验'} · {execution.outcome}</p>
          <p>规划评估 {execution.rule_evaluations ?? '—'} · JEV 违规目标 {execution.jev_violation_targets ?? '—'} · AST 无法判断 {execution.ast_unknown ?? '—'}</p>
          <ObservationArchive scope={{ deployment_digest: row.deployment_digest, project: row.project, point: row.point, execution_id: execution.execution_id }} />
        </div>)}
        {row.unverifiable_ids.map((execution_id) => <div key={execution_id}>
          <p>归档不可完整核验 · <code>{execution_id}</code></p>
          <ObservationArchive scope={{ deployment_digest: row.deployment_digest, project: row.project, point: row.point, execution_id }} />
        </div>)}
      </details>)}
    </>}
    {catalog?.feedback_index_configured && deployment && !!points.length && !current && !error && <p role="status">正在核对归档…</p>}
  </section>;
}

function RecoveryForm({ binding, deployment, initial, busy, recover }: {
  binding: Install; deployment: string; initial?: Unknown; busy?: 'binding' | 'settings' | 'policy';
  recover: (body: Schema['PolicyRegistration']) => void;
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    recover({ attempt_digest: binding.trace.binding.attempt_digest, deployment_digest: deployment,
      unknown_policy: form.get('recovery-policy') as Unknown });
  }
  return <form className="inspection-form" onSubmit={submit}>
    <label>补登记 Unknown 处置<UnknownSelect initial={initial} name="recovery-policy" /></label>
    <button className="soft-btn" disabled={!!busy}>{busy === 'policy' ? '正在补登记…' : '补登记处置策略'}</button>
  </form>;
}

function PointForm({ policy, initial, busy, save }: { policy: Policy; initial?: Point; busy: boolean; save: (body: Schema['PointUpdate']) => void }) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    save({ expected_revision: initial?.revision ?? 0, settings: {
      deployment_digest: policy.deployment.deployment_digest,
      policy_digest: policy.policy_digest,
      project: String(form.get('project')).trim(), point: String(form.get('point')).trim(),
      schedule: String(form.get('schedule')).trim(), alert_level: form.get('alert') as Point['alert_level'],
      desired_unknown_policy: form.get('desired') as Unknown,
    } });
  }

  return <form className="inspection-form" onSubmit={submit}>
    <div className="inspection-form-grid">
      <label>项目 / 区域<input name="project" required maxLength={120} readOnly={!!initial} defaultValue={initial?.project} /></label>
      <label>点位标识<input name="point" required maxLength={120} readOnly={!!initial} defaultValue={initial?.point} /></label>
      <label>生效时段（含时区）<input name="schedule" required maxLength={160} placeholder="08:00–18:00 Asia/Shanghai" defaultValue={initial?.schedule} /></label>
      <label>告警级别<select name="alert" defaultValue={initial?.alert_level ?? 'medium'}>
        {Object.entries(alerts).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select></label>
    </div>
    <label>运维期望 Unknown 处置<UnknownSelect initial={initial?.desired_unknown_policy ?? policy.unknown_policy} name="desired" /></label>
    <p>已登记处置策略为「{unknownText[policy.unknown_policy]}」。此表配置项目、点位、排班、告警级别和期望处置，实际调度与告警投递由宿主接入方执行。</p>
    <button className="primary-btn" disabled={busy}><Save size={15} />{busy ? '正在保存…' : '保存点位配置'}</button>
  </form>;
}

function BindingForm({ release, bundle, busy, primary, bind }: { release: ExactRef; bundle: Schema['CompiledBundle']; busy: boolean; primary: boolean; bind: (body: Schema['InstallRequest']) => void }) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    bind({ release_ref: release, bundle_digest: bundle.bundle_hash,
      approval: { expected_bundle_digest: String(form.get('approved')).trim(), policy_lock: bundle.policy_lock },
      unknown_policy: form.get('unknown') as Unknown,
    });
  }
  return <form className="inspection-form" onSubmit={submit}>
    <label>审批 Bundle 摘要<input name="approved" defaultValue={bundle.bundle_hash} required pattern="sha256:[0-9a-f]{64}" /></label>
    <label>登记 Unknown 处置<UnknownSelect initial="manual_review" name="unknown" /></label>
    <button className={primary ? 'primary-btn' : 'soft-btn'} disabled={busy}><Link2 size={15} />{busy ? '正在绑定…' : '批准并绑定部署'}</button>
  </form>;
}

export function Deployment({ link, open }: { link?: Extract<WorkbenchLink, { page: '部署与策略' }>; open: OpenLink }) {
  const [catalog, setCatalog] = useState<Schema['OperationsCatalog']>();
  const [releases, setReleases] = useState<Schema['SceneListItem'][]>();
  const [releaseKey, setReleaseKey] = useState(link?.ref ? refKey(link.ref) : '');
  const [source, setSource] = useState<Schema['PublishedScene']>();
  const [bundleKey, setBundle] = useState(link?.bundle ?? '');
  const [selected, setSelected] = useState('');
  const [selectedPoint, setPoint] = useState(link?.point ? pointKey(link.point) : '');
  const [receipt, setReceipt] = useState<Install>();
  const [error, setError] = useState('');
  const [sourceError, setSourceError] = useState('');
  const [busy, setBusy] = useState<'binding' | 'settings' | 'policy'>();
  const [saved, setSaved] = useState<Point>();
  const [recompile, setRecompile] = useState<ExactRef>();
  const rule = link?.rule;
  const eligibleReleases = releases?.filter(({ release }) => !rule || release.categories.some(
    (category) => refKey(category.rule_ref) === refKey(rule) && release.active_category_ids.includes(category.category_id),
  ));
  const release = eligibleReleases?.find((row) => refKey(row.ref) === releaseKey);
  const persisted = catalog?.attempts ?? [];
  const attempts = receipt && boundIdentity(receipt) && !persisted.some((row) => attemptKey(row) === attemptKey(receipt))
    ? [...persisted, receipt] : persisted;
  const install = receipt && selected === attemptKey(receipt) ? receipt : attempts.find((row) => attemptKey(row) === selected)
    ?? (!selected && link?.point ? attempts.find((row) => row.policy?.policy_digest === link.point?.policy_digest
      && row.policy?.deployment.deployment_digest === link.point?.deployment_digest
      && (!link.ref || refKey(row.trace.build.release_ref) === refKey(link.ref))
      && (!link.bundle || row.trace.build.bundle_digest === link.bundle)) : undefined);
  const policy = install?.policy ?? undefined;
  const deployment = install && boundIdentity(install);
  const points = (catalog?.points ?? []).filter((point) => point.deployment_digest === policy?.deployment.deployment_digest);
  const point = points.find((row) => pointKey(row) === selectedPoint);
  const currentSource = source && refKey(source.ref) === releaseKey ? source : undefined;
  const bundle = bundleKey ? currentSource?.bundles.find((row) => row.bundle_hash === bundleKey)
    : currentSource?.bundles.length === 1 ? currentSource.bundles[0] : undefined;
  const recoveryRequired = deployment && !policy && currentSource && bundle && install &&
    refKey(install.trace.build.release_ref) === refKey(currentSource.ref) && install.trace.build.bundle_digest === bundle.bundle_hash;

  useEffect(() => {
    let active = true;
    void Promise.all([scenes.list(), operations.list()]).then(([rows, current]) => {
      if (active) { setReleases(rows); setCatalog(current); }
    }).catch((err: unknown) => { if (active) setError(String(err)); });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    if (!release) return;
    let active = true;
    setSourceError('');
    void scenes.read(release.ref).then((row) => {
      if (!active) return;
      if (refKey(row.ref) !== releaseKey) throw new Error('场景回执与请求的精确版本不一致。');
      setSource(row);
    }).catch((err: unknown) => { if (active) setSourceError(String(err)); });
    return () => { active = false; };
  }, [release, releaseKey]);

  async function bind(body: Schema['InstallRequest']) {
    setBusy('binding'); setError(''); setRecompile(undefined); setReceipt(undefined);
    try {
      const result = await operations.bind(body);
      if (refKey(result.trace.build.release_ref) !== refKey(body.release_ref) ||
        result.trace.build.bundle_digest !== body.bundle_digest ||
        (result.policy && (result.policy.deployment.deployment_digest !== boundIdentity(result)
          || result.policy.deployment.bundle_digest !== body.bundle_digest || result.policy.unknown_policy !== body.unknown_policy))) {
        throw new Error('绑定回执与精确发布、Bundle 或处置策略请求不一致。');
      }
      setReceipt(result);
      if (boundIdentity(result)) { setSelected(attemptKey(result)); setPoint(''); setSaved(undefined); }
      setCatalog(await operations.list());
    } catch (err) {
      if (err instanceof OperationConflict && err.code === 'engineering_changed_recompile_selected_release') {
        setSelected('none'); setPoint(''); setSaved(undefined); setRecompile(body.release_ref);
        setError('工程配置已变化（HTTP 409）。请重新编译此发布版本，再选择新 Bundle 摘要。');
      } else setError(err instanceof OperationsUnavailable && ['policy_store_preflight_failed', 'policy_store_unavailable'].includes(err.code)
        ? `处置策略库不可用，绑定未启动（${err.code}）` : String(err));
      try { setCatalog(await operations.list()); } catch { /* Keep the request error visible. */ }
    }
    finally { setBusy(undefined); }
  }

  async function recover(body: Schema['PolicyRegistration']) {
    setBusy('policy'); setError('');
    try {
      const result = await operations.registerPolicy(body);
      if (result.trace.binding.attempt_digest !== body.attempt_digest || boundIdentity(result) !== body.deployment_digest ||
        (result.policy && (result.policy.deployment.deployment_digest !== body.deployment_digest || result.policy.unknown_policy !== body.unknown_policy))) {
        throw new Error('补登记回执与所选绑定或策略不一致。');
      }
      setReceipt(result);
      setSelected(attemptKey(result));
      setCatalog(await operations.list());
    } catch (err) { setError(String(err)); }
    finally { setBusy(undefined); }
  }

  async function save(body: Schema['PointUpdate']) {
    setBusy('settings'); setError(''); setSaved(undefined);
    try {
      const written = await operations.save(body);
      if (written.revision !== body.expected_revision + 1 ||
        Object.entries(body.settings).some(([key, value]) => written[key as keyof Point] !== value)) {
        throw new Error('点位写入回执与提交身份或修订不一致。');
      }
      const current = await operations.list();
      setCatalog(current);
      const record = current.points.find((row) => pointKey(row) === pointKey(written) && row.revision === written.revision
        && Object.entries(body.settings).every(([key, value]) => row[key as keyof Point] === value));
      if (!record) throw new Error('配置回读版本与写入回执不一致。');
      setPoint(pointKey(record));
      setSaved(record);
    } catch (err) {
      setError(err instanceof OperationConflict && err.code === 'point_settings_revision_conflict'
        ? '点位修订冲突（HTTP 409）。已尝试读取当前配置，请核对后再保存。' : String(err));
      // Refresh revisions after a competing writer without replaying the update.
      try { setCatalog(await operations.list()); } catch { /* Keep the original failure visible. */ }
    } finally { setBusy(undefined); }
  }

  const failure = receipt?.trace.binding.outcome;
  function clearInstall() {
    setSelected('none'); setPoint(''); setSaved(undefined); setReceipt(undefined); setError(''); setRecompile(undefined);
  }
  return <div className="inspection">
    {catalog?.registry_status === 'unconfigured' && <p className="inspection-warning">宿主部署登记库未接入。</p>}
    {catalog?.settings_status === 'unconfigured' && <p className="inspection-warning">点位运维配置存储未接入。</p>}
    {error && <div className="inspection-actions"><p role="alert" className="validation-error">{error}</p>
      {recompile && <button type="button" className="soft-btn" onClick={() => open({ page: '场景与发布', ref: recompile })}>前往场景重新编译</button>}
    </div>}
    <div className="inspection-split deployment-split">
      <div className="deployment-column">
      <section className="panel inspection-body">
        <h2>部署绑定与来源快照</h2>
        <label>发布场景 <select value={releaseKey} disabled={!!busy || !eligibleReleases?.length} onChange={(event) => {
          setReleaseKey(event.target.value); setBundle(''); setSource(undefined); setSourceError(''); clearInstall();
        }}>
          <option value="">选择精确发布版本</option>
          {eligibleReleases?.map((row) => <option value={refKey(row.ref)} key={refKey(row.ref)}>{row.ref.asset_id}@{row.ref.version}</option>)}
        </select></label>
        {link?.rule && eligibleReleases?.length === 0 &&
          <p>此算法版本尚无启用的发布场景。请先在场景与发布中选择该版本并完成发布。</p>}
        {sourceError && <p role="alert" className="validation-error">{sourceError}</p>}
        {release && !currentSource && !sourceError && <p role="status">正在回读发布快照与编译包…</p>}
        {currentSource && <div className="inspection-binding-source">
          <AssetVersionRefChip kind="scenario" value={currentSource.ref} />
          {currentSource.bundles.length > 0 ? <><label>编译 Bundle <select value={bundle?.bundle_hash ?? ''} disabled={!!busy} onChange={(e) => { setBundle(e.target.value); clearInstall(); }}>
            {!bundle && <option value="">{bundleKey ? '请求的 Bundle 未找到，请重新选择' : '选择精确 Bundle 摘要'}</option>}
            {currentSource.bundles.map((row) => <option value={row.bundle_hash} key={row.bundle_hash}>{row.compiler_version} · {row.bundle_hash.slice(0, 20)}…{row.bundle_hash.slice(-10)}</option>)}
          </select></label>{bundle && <><code>{bundle.bundle_hash}</code>
            <div className="inspection-actions"><span>审批策略锁</span>
              <AssetVersionRefChip kind="ranking_policy" value={bundle.policy_lock.ranking_policy_ref} />
              <AssetVersionRefChip kind="mapping_policy" value={bundle.policy_lock.mapping_policy_ref} />
            </div></>}</> :
            <button className="soft-btn" onClick={() => open({ page: '场景与发布', ref: currentSource.ref })}>前往场景编译</button>}
        </div>}
        {recoveryRequired && <p>此 Bundle 已成功绑定，可在下方宿主登记中补登记处置策略。</p>}
        {currentSource && bundle && !recoveryRequired && <BindingForm key={bundle.bundle_hash} release={currentSource.ref} bundle={bundle}
          busy={!!busy} primary={!policy || catalog?.settings_status !== 'available'} bind={(body) => void bind(body)} />}
        {receipt && <div className="inspection-binding-result" role={receipt.policy ? 'status' : 'alert'}>
          <strong>{boundIdentity(receipt) ? '已绑定并回读宿主登记' : `绑定拒绝 · ${failure && 'code' in failure ? failure.code : '登记失败'}`}</strong>
          {boundIdentity(receipt) && <span>{policyStatusText[receipt.policy_status]}</span>}
          {boundIdentity(receipt) && <span>{launchStatusText[receipt.launch_status]}</span>}
          <code>{receipt.trace.binding.attempt_digest}</code><Diagnostic value={receipt} />
        </div>}
      </section>
      <section className="panel inspection-body">
        <h2>宿主绑定登记</h2>
        <label>绑定回执 <select value={install ? attemptKey(install) : ''} disabled={!!busy || !attempts.length} onChange={(event) => {
          setSelected(event.target.value || 'none'); setPoint(''); setSaved(undefined); setReceipt(undefined); setError('');
        }}>
          <option value="">选择绑定回执</option>
          {attempts.map((row) => <option key={attemptKey(row)} value={attemptKey(row)}>{row.trace.build.release_ref.asset_id}@{row.trace.build.release_ref.version} · {boundIdentity(row) ? row.policy ? unknownText[row.policy.unknown_policy] : '已绑定 / 无工作台策略' : '拒绝'} · {row.trace.binding.attempt_digest.slice(-10)}</option>)}
        </select></label>
        {catalog && !attempts.length && <p>暂无宿主绑定回执。</p>}
        {install && <>
          <dl className="inspection-identity">
            <dt>来源快照</dt><dd><AssetVersionRefChip kind="scenario" value={install.trace.build.release_ref} /></dd>
            <dt>Bundle 摘要</dt><dd><code>{install.trace.build.bundle_digest}</code></dd>
            <dt>构建摘要</dt><dd><code>{install.trace.build.build_digest}</code></dd>
            <dt>部署身份</dt><dd><code>{boundIdentity(install) ?? '绑定拒绝'}</code></dd>
            <dt>安装登记</dt><dd>{install.trace.binding.registry_id}@{install.trace.binding.registry_revision}</dd>
            <dt>处置策略状态</dt><dd>{policyStatusText[install.policy_status]}</dd>
            <dt>本次绑定评测</dt><dd>{launchStatusText[install.launch_status]}</dd>
            {install.launch_evaluation && 'evaluation_reports' in install.launch_evaluation &&
              install.launch_evaluation.evaluation_reports.map(({ rule_ref, report_ref }) => <div className="contents" key={refKey(rule_ref)}>
                <dt>{rule_ref.asset_id}@{rule_ref.version}</dt>
                <dd><EvaluationLink open={open} target={evaluationTarget('rule', { ref: rule_ref, report: report_ref })}>
                  查看本次绑定的报告 {report_ref.content_hash.slice(-12)}
                </EvaluationLink></dd>
              </div>)}
            {policy && <><dt>处置策略身份</dt><dd><code>{policy.policy_digest}</code></dd></>}
          </dl><Diagnostic value={install} />
          {deployment && !policy && <RecoveryForm key={attemptKey(install)} binding={install} deployment={deployment}
            initial={install.requested_unknown_policy ?? undefined} busy={busy} recover={(body) => void recover(body)} />}
        </>}
      </section>
      </div>
      <div className="deployment-column">
      <RuntimeFeedback key={JSON.stringify([deployment, points.map(pointKey)])} policy={policy} points={points} catalog={catalog} open={open} />
      <section className="panel inspection-body">
        <h2>上线范围与运维配置</h2>
        {!policy && <p>请选择带处置策略的成功绑定。</p>}
        {policy && catalog?.settings_status === 'available' && <>
          <label>配置点位 <select value={selectedPoint} disabled={!!busy} onChange={(event) => { setPoint(event.target.value); setSaved(undefined); setError(''); }}>
            <option value="">新增点位</option>
            {points.map((row) => <option key={pointKey(row)} value={pointKey(row)}>{row.project} / {row.point}</option>)}
          </select></label>
          {point && point.policy_digest !== policy.policy_digest && <p>保存将使此点位关联当前选择的已登记处置策略。</p>}
          <PointForm key={JSON.stringify([policy.policy_digest, selectedPoint, point?.revision])}
            initial={point} policy={policy} busy={!!busy} save={(body) => void save(body)} />
          {saved && <p role="status">已保存并回读配置 {saved.project} / {saved.point} · 修订 {saved.revision}</p>}
        </>}
      </section>
      </div>
    </div>
    {!!points.length && <section className="panel"><h2 className="inspection-table-heading">部署点位清单</h2>
      <Table name="部署点位清单" headings={['项目', '点位', '生效时段', '告警级别', '期望 Unknown 处置', '操作']}>
        {points.map((row) => <tr key={pointKey(row)}><th scope="row">{row.project}</th><td>{row.point}</td><td>{row.schedule}</td>
          <td>{alerts[row.alert_level]}</td><td>{unknownText[row.desired_unknown_policy]}</td>
          <td className="inspection-row-actions"><button disabled={!!busy} onClick={() => {
            const target = attempts.find((attempt) => attempt.policy?.policy_digest === row.policy_digest);
            if (target) { setSelected(attemptKey(target)); setPoint(pointKey(row)); setError(''); setSaved(undefined); }
          }}>编辑配置</button></td></tr>)}
      </Table>
    </section>}
  </div>;
}
