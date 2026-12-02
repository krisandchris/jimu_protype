import type { Schema } from './api/workbench';
import { corruptReportMessage } from './api/workbench';
import { AssetVersionRefChip } from './components';
import './validation/validation.css';

function causes(issues: Schema['SnapshotIssue'][]) {
  const groups = new Map<string, Schema['SnapshotIssue'][]>();
  for (const issue of issues) {
    const ref = issue.reference;
    const key = JSON.stringify(ref
      ? [issue.code, ref.asset_id, ref.version, ref.content_hash]
      : [issue.code, issue.asset_type, issue.asset_id, issue.version, issue.path]);
    const group = groups.get(key) ?? [];
    group.push(issue);
    groups.set(key, group);
  }
  return [...groups.entries()];
}

const offline = { passed: '通过', blocked: '阻断', not_evaluated: '未评测' } as const;
const outcome = { passed: '达标', failed: '未达标', missing: '缺少该修订的评测证据' } as const;
const evaluationIssues: Record<Schema['ReportSelectionIssue']['code'], string> = {
  report_required: '请选择此规则的唯一报告',
  duplicate_rule_selection: '同一规则选入多份报告',
  unexpected_rule: '报告所选规则未在发布清单内',
  report_not_found: '报告未找到',
  report_identity_mismatch: '报告版本、摘要、规则或证据身份不符',
  report_gate_failed: '报告门禁或已登记的 P/R 门禁未通过',
  report_replay_source_required: '缺少可核证的规则回放来源，请执行并保存离线评测',
  report_replay_source_invalid: '持久化回放与报告锁定的数据、规则或样本不一致',
  report_scope_incomplete: '报告未覆盖场景规则要求的全部主体版本与目标类型组合',
  release_evaluation_unproven: '缺少可核验的发布评测关联，请签发新场景版本',
  release_evaluation_not_published: '请先签发并锁定已选报告，再绑定部署',
  release_evaluation_conflict: '提交的报告与已签发的关联不一致',
  release_evaluation_lock_corrupt: '已存发布评测锁损坏，需核对资产库中的签发记录',
  evaluation_report_corrupt: corruptReportMessage,
};
const rate = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 });
export function percent(value: number | null | undefined) {
  return value == null ? '未定义' : rate.format(value);
}

export function GateResult({ gate, selected = false }: { gate: Schema['ReleaseGate']; selected?: boolean }) {
  const corruptRules = new Set(gate.evaluation_issues?.filter((row) => row.code === 'evaluation_report_corrupt')
    .map(({ rule_ref }) => JSON.stringify(rule_ref)));
  const offlineRows = gate.offline.filter((row) => row.status !== 'missing' || !corruptRules.has(JSON.stringify(row.rule_ref)));
  const { snapshot, issues } = gate.structural;
  const roots = causes(issues);
  return (
    <section className="validation-stack" aria-label="发布双门禁">
      <div className="validation-halves">
        <div className={'validation-gate ' + (snapshot ? 'passed' : 'failed')}>
          <h2>门禁 A · 引用完整性 · {snapshot ? '通过' : '阻断'}</h2>
          <p>{snapshot ? `已核对 ${snapshot.assets.length} 项精确资产` : `发现 ${roots.length} 个根因，波及 ${issues.length} 处路径`}</p>
        </div>
        <div className={'validation-gate ' + (gate.offline_status === 'passed' ? 'passed' : 'failed')}>
          <h2>门禁 B · 离线效果 · {offline[gate.offline_status]}</h2>
          <p>{gate.offline.length
            ? `${gate.offline.filter((row) => row.status === 'passed').length} / ${gate.offline.length} 项${selected ? '选入' : '启用'}规则达标`
            : '当前没有可核证的规则。'}</p>
        </div>
      </div>
      {roots.map(([key, group]) => {
        const root = group[0];
        return (
          <details key={key} className="validation-cause">
            <summary>
              <span className="validation-tag failed">{root.code === 'missing_reference' ? '根因缺失' : root.code}</span>
              {' '}<strong>{root.reference ? `${root.reference.asset_id}@${root.reference.version}` : root.asset_id ?? root.path}</strong>
              {' '}<span>追踪 {group.length} 处受影响路径</span>
            </summary>
            {root.reference && <p><code className="validation-digest">{root.reference.content_hash}</code></p>}
            <ul>{group.map((issue, index) => (
              <li key={index}>
                <strong>{issue.asset_id}@{issue.version}</strong> · <code>{issue.path}</code>
                <p><code>{issue.code}</code> · {issue.detail}</p>
              </li>
            ))}</ul>
          </details>
        );
      })}
      {!!gate.evaluation_issues?.length && <ul className="validation-checks" aria-label="评测报告选择问题">
        {gate.evaluation_issues.map((issue, index) => <li key={index}>
          <div className="validation-inline">
            <AssetVersionRefChip kind="rule" value={issue.rule_ref} />
            <span className="validation-tag failed">{evaluationIssues[issue.code]}</span>
          </div>
          {issue.report_ref && <p><code className="validation-digest">{issue.report_ref.asset_id}@{issue.report_ref.version} · {issue.report_ref.content_hash}</code></p>}
        </li>)}
      </ul>}
      {!!offlineRows.length && (
        <ul className="validation-checks">
          {offlineRows.map((row) => (
            <li key={JSON.stringify(row.rule_ref)}>
              <div className="validation-inline">
                <AssetVersionRefChip value={row.rule_ref} kind="rule" />
                <span className={'validation-tag ' + row.status}>{outcome[row.status]}</span>
                {row.dataset_ref && <AssetVersionRefChip value={row.dataset_ref} kind="dataset" />}
              </div>
              {row.dataset_ref && (
                <p className="validation-muted tabular-nums">
                  精确率 {percent(row.precision)}（门槛 {percent(row.minimum_precision)}） · 召回率 {percent(row.recall)}（门槛 {percent(row.minimum_recall)}）
                </p>
              )}
              {row.evidence_digest && <details><summary>离线报告摘要</summary><code className="validation-digest">{row.evidence_digest}</code></details>}
            </li>
          ))}
        </ul>
      )}
      <p role="status" className={gate.ready ? 'validation-complete' : 'validation-blocked'}>
        {gate.ready ? '两项门禁通过' : '发布受阻'}
      </p>
    </section>
  );
}
