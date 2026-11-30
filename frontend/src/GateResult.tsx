import type { Schema } from './api/workbench';

function causes(issues: Schema['SnapshotIssue'][]) {
  const groups = new Map<string, { label: string; issues: Schema['SnapshotIssue'][] }>();
  for (const i of issues) {
    const r = i.reference;
    const missingRef = [
      'missing_reference',
      'unselected_reference',
      'reference_hash_mismatch',
    ].includes(i.code);
    const cause = missingRef ? '引用无法解析' : i.code;
    const key = JSON.stringify(
      r
        ? [cause, r.asset_id, r.version, r.content_hash]
        : [cause, i.asset_type, i.asset_id, i.version, i.path],
    );
    const group = groups.get(key) ?? {
      label: [cause, r ? `${r.asset_id}@${r.version}` : i.asset_id].filter(Boolean).join(' · '),
      issues: [],
    };
    group.issues.push(i);
    groups.set(key, group);
  }
  return [...groups.entries()];
}

export function GateResult({ gate }: { gate: Schema['ReleaseGate'] }) {
  const { snapshot, issues } = gate.structural;
  return (
    <section className="panel p-5 space-y-4" aria-label="发布双门禁">
      <h2 className="font-semibold">发布双门禁</h2>
      <p role="status" className="text-sm font-medium">
        {gate.ready ? '两项门禁通过' : '发布受阻'}
      </p>
      <h3 className="font-medium">声明完整性 · {snapshot ? '通过' : '阻断'}</h3>
      {snapshot && (
        <p className="break-all text-sm">
          {snapshot.release.scenario_id} @ {snapshot.release.version} · {snapshot.assets.length}{' '}
          项资产
        </p>
      )}
      {causes(issues).map(([key, group]) => (
        <details key={key} open className="text-sm">
          <summary>
            {group.label}（{group.issues.length} 处）
          </summary>
          <ul className="ml-4 list-disc">
            {group.issues.map((i, n) => (
              <li key={n}>
                <code>{i.code}</code> · {i.asset_id} <code>{i.path}</code> · {i.detail}
              </li>
            ))}
          </ul>
        </details>
      ))}
      <h3 className="font-medium">
        离线评测 ·{' '}
        {{ passed: '通过', blocked: '阻断', not_evaluated: '未评测' }[gate.offline_status]}
      </h3>
      <ul className="space-y-2 text-sm">
        {gate.offline.map((r) => (
          <li key={r.rule_ref.content_hash} className="break-all">
            <code>
              {r.rule_ref.asset_id}@{r.rule_ref.version}
            </code>{' '}
            · {{ passed: '达标', failed: '未达标', missing: '缺少该修订的评测证据' }[r.status]}
            {r.dataset_ref && (
              <p>
                数据集 {r.dataset_ref.asset_id}@{r.dataset_ref.version} · 精确率{' '}
                {r.precision ?? '未定义'}（门槛 {r.minimum_precision}） · 召回率{' '}
                {r.recall ?? '未定义'}（门槛 {r.minimum_recall}）
              </p>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
