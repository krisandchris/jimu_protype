import { useEffect, useState } from 'react';
import { ArrowRight } from 'lucide-react';
import { refKey } from '../algorithm/ast';
import { operations, scenes } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { AssetVersionRefChip } from '../components';
import type { OpenLink } from './evaluationLinks';
import { SceneNodePreviews } from './SceneNodePreviews';

type Bundle = Schema['CompiledBundle'];
type Snapshot = Schema['DeclarativeSnapshot'];
type Draft = Pick<Schema['SceneSelection'], 'categories' | 'active_category_ids'>;
type View = { scene: Schema['PublishedScene']; goTo?: OpenLink; initialBundle?: string } | { selection: Draft; snapshot?: Snapshot };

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
    {digest && !bundle && <p role={error ? 'alert' : 'status'}>{error ? '无法读取所选编译产物。' : '正在读取所选编译产物…'}</p>}
    {bundle && <details className="preview">
      <summary>技术元数据</summary>
      <div className="validation-receipt">
        <h3>CompiledBundle · {bundle.compiler_version}</h3>
        <dl>
          <dt>精确发布</dt><dd><AssetVersionRefChip kind="scenario" value={bundle.source_snapshot_ref} /></dd>
          <dt>Bundle 摘要</dt><dd><code>{bundle.bundle_hash}</code></dd>
        </dl>
      </div>
      {graph ? <InstalledSource key={bundle.bundle_hash} bundle={bundle} /> : <p>安装来源 · M2.2/1 仅支持静态交接，六节点安装与执行不可用。</p>}
    </details>}
    {'goTo' in view && view.goTo && bundle && graph && <button className="soft-btn" onClick={() =>
      view.goTo?.({ page: '部署与策略', ref: bundle.source_snapshot_ref, bundle: bundle.bundle_hash })}>前往部署与策略 <ArrowRight /></button>}
    <SceneNodePreviews key={digest} compiled={current} snapshot={snapshot} metadata={graph && ((node) => {
      const locks = graph.bindings.filter((row) => row.stage === node);
      return locks.length ? <details><summary>技术元数据</summary><Locks locks={locks} /></details> : null;
    })} />
  </section>;
}
