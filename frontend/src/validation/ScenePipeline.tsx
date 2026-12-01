import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { ArrowRight } from 'lucide-react';
import { refKey } from '../algorithm/ast';
import { operations, scenes } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { ObservationHostNotice, PromptDiagnostics } from '../capabilities/ObservationHostNotice';
import { AssetVersionRefChip } from '../components';
import { EvaluationLink } from './evaluationLinks';
import type { OpenLink } from './evaluationLinks';
import { ObservationSimulation } from './ObservationSimulation';

type Bundle = Schema['CompiledBundle'];
type Snapshot = Schema['DeclarativeSnapshot'];
type Draft = Pick<Schema['SceneSelection'], 'categories' | 'active_category_ids'>;
type View = { scene: Schema['PublishedScene']; goTo?: OpenLink; initialBundle?: string } | { selection: Draft; snapshot?: Snapshot };

const nodes = [
  ['n01', 'N01 质量门禁'],
  ['n02', 'N02 触发与路由'],
  ['n03', 'N03 主体定位'],
  ['n04', 'N04 联合观察'],
  ['n05', 'N05 工具执行'],
  ['n06', 'N06 联合判定'],
] as const;
type Node = typeof nodes[number][0];

const runtimePath: Record<Node, string> = {
  n01: '执行归档中的质量结果和 N01 尝试可证明早退。拒绝或策略拒绝降级后跳过下游。',
  n02: '宿主触发记录可证明命中、模式和校准。零规则命中走 Clean Frame，并跳过 N03 和后续节点。',
  n03: '宿主按命中主体和安装锁渲染定位请求。规划后零有效评估走 Clean Frame。',
  n04: '在部署与策略的运行态效果回流中选择点位和精确执行记录，可打开 N04 分片和重试归档。',
  n05: '执行归档中的最终执行记录可证明工具调用或跳过。N05 与 N04 并行，工具事实带作用域。',
  n06: 'N04 最终尝试与 N05 最终执行的校验事实同时供给 N06 与 AST 两个并行分支。N04 未收敛时跳过两支及 Comparator。',
};

function Payload({ label, value }: { label: string; value: unknown }) {
  return <details><summary>{label}</summary><pre>{JSON.stringify(value, null, 2)}</pre></details>;
}

function Locks({ locks }: { locks: Schema['NodeAdapterBinding'][] }) {
  return locks.map((lock) => <div key={lock.slot_id} className="scene-node-locks">
    <strong>{lock.slot_id} · {lock.io_version}</strong>
    <dl>
      <dt>适配器</dt><dd><AssetVersionRefChip value={lock.adapter_ref} kind="adapter" /></dd>
      <dt>实现</dt><dd><AssetVersionRefChip value={lock.implementation_ref} kind="implementation" /></dd>
      {lock.renderer_ref && <><dt>渲染器</dt><dd><AssetVersionRefChip value={lock.renderer_ref} kind="renderer" /></dd></>}
      {lock.model_binding_ref && <><dt>模型绑定</dt><dd><AssetVersionRefChip value={lock.model_binding_ref} kind="model_binding" /></dd></>}
    </dl>
  </div>);
}

function compiledNodes(bundle: Bundle, observation: Schema['SceneObservationPreview'], open?: OpenLink): Record<Node, ReactNode> {
  const manifest = bundle.engineering_manifest;
  const graph = 'graph' in manifest ? manifest : undefined;
  const quality = manifest.image_quality_policy;
  const route = graph?.graph.bindings.find((row) => row.stage === 'n06')?.io_version;
  const groundingRenderer = graph?.graph.bindings.find((row) => row.stage === 'n03')?.renderer_ref;
  return {
    n01: <>
      <p>质量策略 <code>{quality.policy_version}</code> · <code>{quality.content_hash}</code> · 降级动作 <code>{quality.degraded_action}</code></p>
      <Payload label="质量策略与阈值" value={quality} />
    </>,
    n02: graph ? <>
      <p>活跃类别 {bundle.active_category_ids.join('、')} · {graph.selection.length} 条工程路由规则</p>
      <Payload label="规则、适用主体和触发声明" value={graph.selection} />
      <Payload label="锁定的提示词投影" value={graph.prompts} />
    </> : <p>此 M2.2/1 Bundle 缺少图工程绑定，N02 图路由不可用。</p>,
    n03: graph ? <>
      <p>定位 Profile 版本 <code>{graph.graph.execution_config.grounding_profile_version}</code></p>
      {groundingRenderer?.asset_id === 'n03-gam-renderer' && <p>GAM 渲染锁版本 <code>{groundingRenderer.version}</code> · {
        groundingRenderer.version === '2' ? '英文逗号分隔'
          : groundingRenderer.version === '1' ? '密集框提示语法' : '请核对安装渲染器的协议'
      }</p>}
      {graph.graph.grounding_profiles.map(({ subject_ref, profile }) => (
        <div key={refKey(subject_ref)}>
          <AssetVersionRefChip value={subject_ref} kind="subject" />
          {Array.isArray(profile?.terms) ? <ol aria-label="按锁定顺序的定位词">
            {profile.terms.map((term, index) => <li key={index}>{String(term)}</li>)}
          </ol> : <p>该 Profile 未提供可展示的词条。</p>}
          <Payload label="定位 Profile" value={profile} />
        </div>
      ))}
      {!graph.graph.grounding_profiles.length && <p>此 Bundle 无定位 Profile。</p>}
    </> : <p>此 M2.2/1 Bundle 缺少图工程绑定，N03 Profile 不可用。</p>,
    n04: <>
      <p>{bundle.n04_plan.question_catalog.entries.length} 项问项目录 · {bundle.n04_plan.entries.length} 项静态观察条目</p>
      {graph && <p>重试配置 · 最多 {graph.graph.execution_config.n04_max_attempts} 次尝试 · 部分失败重试 {graph.graph.execution_config.retry_partial ? '启用' : '停用'}</p>}
      <Payload label="问项目录、字段与静态观察编排" value={bundle.n04_plan} />
      <Payload label="各规则的问项绑定及字段依赖" value={bundle.rules.map(({ compiled_ast, question_bindings }) => ({
        rule_ref: compiled_ast.rule_ref,
        question_bindings,
        field_bindings: compiled_ast.bindings.filter(({ dependency }) => 'question_ref' in dependency),
      }))} />
      <JointObservation preview={observation} open={open} />
      <ObservationSimulation bundle={bundle} preview={observation} />
    </>,
    n05: <>
      <p>{bundle.n05_plan.steps.length ? `${bundle.n05_plan.steps.length} 个步骤` : '空计划 · 编译步骤为 0'}</p>
      <p>{graph?.graph.bindings.some(({ stage }) => stage === 'n05') ? '已锁定 N05 工具适配器' : '此 Bundle 未配置 N05 工具适配器'}</p>
      <Payload label="工具引用、作用域、绑定和依赖" value={bundle.n05_plan} />
    </>,
    n06: <>
      <p>{route === 'object-rule-match/v1' ? '已锁定对象–规则评分协议 · 跳过 Comparator'
        : route ? '已锁定旧 WP-A2 JEV 协议 · 按冻结优先级执行 Comparator'
        : '当前 Bundle 提供静态目录和策略 · 未提供可安装的 N06 协议锁'}</p>
      <p>类别目录摘要 <code>{bundle.category_catalog.catalog_digest}</code></p>
      <Payload label="类别目录、排序与映射策略" value={{ catalog: bundle.category_catalog, ranking: bundle.ranking_policy, mapping: bundle.mapping_policy, policy_lock: bundle.policy_lock }} />
      <Payload label="已编译 AST 与规则依赖" value={bundle.rules} />
    </>,
  };
}

function declarationNodes(draft: Draft, snapshot?: Snapshot): Record<Node, ReactNode> {
  return {
    n01: <p>质量门禁属于工程编译配置。声明态未生成质量策略锁。</p>,
    n02: <><p>已选 {draft.categories.length} 类 · 启用 {draft.active_category_ids.length} 类</p>
      <Payload label="规则引用与启用声明" value={{ categories: draft.categories, active_category_ids: draft.active_category_ids }} /></>,
    n03: snapshot ? <Payload label="主体声明与锁定引用" value={snapshot.assets.filter((asset) => asset.asset_type === 'subject')} /> : <p>生成候选清单后可查看依赖规则的主体声明。</p>,
    n04: snapshot ? <Payload label="问项声明与锁定引用" value={snapshot.release.question_refs} /> : <p>生成候选清单后可查看规则的问项引用。</p>,
    n05: snapshot ? <Payload label="声明态工具引用" value={snapshot.release.tool_refs} /> : <p>生成候选清单后可查看规则的工具引用。</p>,
    n06: snapshot ? <Payload label="排序和映射策略锁" value={[snapshot.release.ranking_policy_ref, snapshot.release.mapping_policy_ref]} /> : <p>策略来自候选选用的精确发布模板。</p>,
  };
}

function InstalledSource({ bundle }: { bundle: Bundle }) {
  const [catalog, setCatalog] = useState<Schema['OperationsCatalog']>();
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    void operations.list().then((result) => { if (active) setCatalog(result); })
      .catch((err: unknown) => { if (active) setError(String(err)); });
    return () => { active = false; };
  }, []);
  const matching = catalog?.attempts.filter(({ trace }) => trace.build.bundle_digest === bundle.bundle_hash
    && refKey(trace.build.release_ref) === refKey(bundle.source_snapshot_ref));
  const bound = matching?.map(({ trace }) => trace.binding.outcome)
    .find((outcome) => 'deployment_digest' in outcome);
  return <div className="scene-provenance">
    <p><strong>安装回执 · /api/v1/operations</strong></p>
    {error ? <p role="alert">宿主登记读取失败 · {error}</p>
      : !catalog ? <p role="status">正在读取宿主登记…</p>
      : catalog.registry_status === 'unconfigured' ? <p>部署登记源未配置。</p>
      : bound ? <p>宿主已绑定 · <code>{bound.deployment_digest}</code></p>
      : matching?.length ? <p>宿主有绑定尝试，未读到成功回执。</p> : <p>此发布和 Bundle 暂无宿主绑定回执。</p>}
  </div>;
}

export function ScenePipeline(view: View) {
  const scene = 'scene' in view ? view.scene : undefined;
  const single = scene?.bundles.length === 1 ? scene.bundles[0].bundle_hash : '';
  const initial = 'initialBundle' in view ? view.initialBundle : undefined;
  const [picked, setPicked] = useState(initial ?? '');
  const digest = picked || single;
  const [preview, setPreview] = useState<Schema['SceneCompiledPreview']>();
  const [error, setError] = useState('');
  const ref = scene?.ref;
  useEffect(() => {
    const controller = new AbortController();
    setPreview(undefined);
    setError('');
    if (ref && digest) {
      void scenes.compiledPreview({ release_ref: ref, bundle_digest: digest }, controller.signal).then((result) => {
        if (controller.signal.aborted) return;
        if (refKey(result.release_ref) !== refKey(ref) || refKey(result.bundle.source_snapshot_ref) !== refKey(ref)
            || result.bundle.bundle_hash !== digest || result.observation.bundle_hash !== digest) {
          throw new Error('编译投影回读与所选发布及 Bundle 不一致。');
        }
        setPreview(result);
      }).catch((err: unknown) => { if (!controller.signal.aborted) setError(String(err)); });
    }
    return () => controller.abort();
  }, [ref, digest]);
  const current = preview?.bundle.bundle_hash === digest ? preview : undefined;
  const bundle = current?.bundle;
  const snapshot = 'selection' in view ? view.snapshot : view.scene.snapshot;
  const declaration = 'selection' in view ? view.selection : view.scene.snapshot.release;
  const contents = current ? compiledNodes(current.bundle, current.observation, 'goTo' in view ? view.goTo : undefined) : declarationNodes(declaration, snapshot);
  const graph = bundle?.compiler_version === 'M3.1/2' && 'graph' in bundle.engineering_manifest ? bundle.engineering_manifest.graph : undefined;
  return <section className="panel validation-pad scene-pipeline" aria-label="六节点编译交接">
    <div className="validation-row">
      <h2>六节点编译交接</h2>
      {scene && scene.bundles.length > 1 && <label className="scene-template">编译 Bundle
        <select value={picked} onChange={(event) => setPicked(event.target.value)}>
          <option value="">请选择精确 Bundle 摘要</option>
          {scene.bundles.map((row) => <option key={row.bundle_hash} value={row.bundle_hash}>{row.compiler_version} · {row.bundle_hash}</option>)}
        </select>
      </label>}
    </div>
    {!!scene?.bundles.length && !digest && <p role="status">该发布有多份编译产物。请选择一个摘要读取投影。</p>}
    {digest && !bundle && <p role={error ? 'alert' : 'status'}>{error || '正在按发布引用与 Bundle 摘要回读…'}</p>}
    {bundle && <>
      <div className="validation-receipt">
        <h3>CompiledBundle · {bundle.compiler_version}</h3>
        <dl>
          <dt>精确发布</dt><dd><AssetVersionRefChip kind="scenario" value={bundle.source_snapshot_ref} /></dd>
          <dt>Bundle 摘要</dt><dd><code>{bundle.bundle_hash}</code></dd>
        </dl>
        {'goTo' in view && view.goTo && graph && <button className="soft-btn" onClick={() =>
          view.goTo?.({ page: '部署与策略', ref: bundle.source_snapshot_ref, bundle: bundle.bundle_hash })}>前往部署与策略 <ArrowRight /></button>}
      </div>
      {graph ? <InstalledSource key={bundle.bundle_hash} bundle={bundle} /> : <p>安装来源 · M2.2/1 仅支持静态交接，六节点安装与执行不可用。</p>}
    </>}
    <div className="scene-node-list" key={digest}>
      {nodes.map(([node, title]) => <details className="scene-node" key={node} data-node={node}>
        <summary>{title} <span className="validation-tag">{bundle ? bundle.compiler_version : '声明态'}</span></summary>
        <div className="scene-node-body">
          <p className="validation-muted">来源 · {bundle ? `精确编译产物 ${bundle.bundle_hash}` : '场景声明及精确引用'}</p>
          {contents[node]}
          {graph && <Locks locks={graph.bindings.filter((row) => row.stage === node)} />}
          {bundle && <p className="scene-provenance"><strong>运行来源 · </strong>
            {graph ? runtimePath[node] : '当前编译版本无图执行能力。'}
          </p>}
        </div>
      </details>)}
    </div>
  </section>;
}

function JointObservation({ preview, open }: { preview: Schema['SceneObservationPreview']; open?: OpenLink }) {
  if (preview.coordinate_catalog) return <details className="joint-observation preview">
    <summary>N04 编译预览 · 模型固定指令与场景题库</summary>
    <details><summary>L1 固定指令</summary><pre className="snippet-text">{preview.system_prompt}</pre></details>
    <details><summary>L2 场景题库</summary><pre className="snippet-text">{preview.text.slice(preview.system_prompt.length + 1)}</pre></details>
    <p>平台侧短键与精确问题版本，可在能力中心查阅单题模型片段和资产契约。</p>
    <ul aria-label="短键与精确版本">
      {preview.question_groups.map((group) => <li key={group.question_index}>
        <code>{group.short_key}</code>{' '}
        {open ? <EvaluationLink open={open} target={{ page: '能力中心', ref: group.question_ref }}>
          {group.question_ref.asset_id}@{group.question_ref.version}
        </EvaluationLink> : <AssetVersionRefChip value={group.question_ref} kind="question" />}
      </li>)}
    </ul>
  </details>;
  return <details className="joint-observation preview">
    <summary>N04 观察判据编排预览</summary>
    <ObservationHostNotice />
    <p className="snippet-meta">
      <span>编译目录全集 · {preview.question_groups.length} 个问项</span>
      <strong>{preview.character_count} 字</strong>
    </p>
    <p>全局指令、题级指引、字段行及分隔换行按 Unicode 码点计数。</p>
    <details>
      <summary>工作台全局指令预览</summary>
      <pre className="snippet-text">{preview.system_prompt}</pre>
    </details>
    <div aria-label="多题合并平铺">
      {preview.question_groups.map((group) => <div className="joint-question" key={group.question_index}>
        <PromptDiagnostics items={group.diagnostics} />
        {group.guidance.length > 0 && <div className="observation-guidance">
          <strong>题级执行指引</strong>
          <pre className="snippet-text" data-preview-text>{group.guidance.join('\n')}</pre>
        </div>}
        <ol start={group.first_line + 1} aria-label="逻辑字段行与精确版本">
          {preview.lines.slice(group.first_line, group.first_line + group.line_count).map((line, offset) => (
            <li className="joint-field" key={line.field_key}>
              <pre className="snippet-text" data-preview-text>{line.text}</pre>
              <div className="joint-field-owner">
                <span>字段行 {group.first_line + offset + 1}</span>
                <AssetVersionRefChip value={group.question_ref} kind="question" />
              </div>
            </li>
          ))}
        </ol>
      </div>)}
    </div>
  </details>;
}
