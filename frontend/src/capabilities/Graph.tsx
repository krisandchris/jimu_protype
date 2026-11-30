import { ArrowDown, ArrowUpRight, Network } from 'lucide-react';
import type { CatalogAsset, Schema } from '../api/workbench';
import { assetRef } from '../api/workbench';
import { LifecycleBadge } from '../components';
import { kinds, resolveAsset } from './model';
import type { Kind } from './model';

export function AlgorithmGraph({
  rule,
  items,
  inspect,
}: {
  rule: Schema['RuleDefinition-Output'];
  items: CatalogAsset[];
  inspect: (a: CatalogAsset) => void;
}) {
  function card(a: CatalogAsset) {
    const meta = kinds[a.asset_type];
    const description =
      a.asset_type === 'rule'
        ? Object.values(a.violation_semantics)
            .map((v) => (typeof v === 'string' ? v : JSON.stringify(v)))
            .filter((v) => v !== a.name)
            .join(' · ')
        : a.description;
    return (
      <button
        key={a.asset_type + a.content_hash + a.version}
        className="graph-node"
        data-kind={a.asset_type}
        onClick={() => inspect(a)}
      >
        <span className="node-type">
          <meta.icon size={15} />
          {meta.label}
          <code>
            {assetRef(a).asset_id}@{a.version}
          </code>
          <ArrowUpRight size={15} />
        </span>
        <strong className="node-name">{a.name}</strong>
        {a.asset_type === 'question' ? (
          <span className="field-tags">
            {a.output_fields.map((f) => (
              <small key={f.field_key}>
                {f.name === f.field_key ? f.field_key : [f.name, f.field_key].join(' · ')}
              </small>
            ))}
          </span>
        ) : (
          description && <span className="node-description">{description}</span>
        )}
      </button>
    );
  }
  function linked(kind: Kind, refs: Schema['AssetVersionRef'][]) {
    const unique = [
      ...new Map(
        refs.map((r) => [JSON.stringify([r.asset_id, r.version, r.content_hash]), r]),
      ).values(),
    ];
    return unique.map((r) => {
      const a = resolveAsset(items, kind, r);
      return a ? (
        card(a)
      ) : (
        <p role="alert" className="problem" key={r.content_hash}>
          缺少精确版本 {r.asset_id}@{r.version} · {r.content_hash}
        </p>
      );
    });
  }
  return (
    <section className="surface">
      <div className="section-title">
        <Network size={17} />
        <h2>算法组成图</h2>
        <LifecycleBadge status={rule.lifecycle_status} />
      </div>
      <div className="graph-canvas dot-grid">
        <div className="graph-layers">
          {card(rule)}
          <ArrowDown className="connector" />
          <div className="node-group">
            {linked(
              'question',
              rule.question_dependencies.map((d) => d.question_ref),
            )}
            {linked(
              'tool',
              rule.tool_plan_steps.map((s) => s.tool_ref),
            )}
            {!rule.question_dependencies.length && !rule.tool_plan_steps.length && (
              <p>无观察问题或工具依赖</p>
            )}
          </div>
          <ArrowDown className="connector" />
          <div className="node-group subject-nodes">
            {linked('subject', rule.applicable_subject_refs)}
          </div>
        </div>
      </div>
    </section>
  );
}
