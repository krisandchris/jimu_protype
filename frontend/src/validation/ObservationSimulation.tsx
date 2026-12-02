import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { refKey } from '../algorithm/ast';
import { scenes } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { N04ModelInput } from '../capabilities/N04ModelInput';
import { previewText } from '../previewFields';

type Bundle = Schema['CompiledBundle'];
type Preview = Schema['SceneObservationPreview'];
type Target = { id: string; subject: string; coordinates: string; kind: 'OBJECT' | 'OBJECT_GROUP' };

export function ObservationSimulation({ bundle, preview }: { bundle: Bundle; preview: Preview }) {
  const manifest = bundle.engineering_manifest;
  if (!('graph' in manifest)) return <p>缺少图工程配置，无法模拟假定目标。</p>;
  return <SimulationForm bundle={bundle} manifest={manifest} preview={preview} />;
}

export function SimulationForm({ bundle, manifest, preview, question }: {
  bundle: Bundle; manifest: Schema['GraphEngineeringManifest']; preview: Preview;
  question?: Schema['AssetVersionRef'];
}) {
  const subjects = manifest.graph.grounding_profiles.map((row) => row.subject_ref);
  const [dimensions, setDimensions] = useState({ width: 1000, height: 800 });
  const [targets, setTargets] = useState<Target[]>([]);
  const [reply, setReply] = useState<Schema['ObservationSimulation']>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController>(null);
  const findSubject = (questionSuffix: string) => {
    const choices = new Map(bundle.rules.filter((rule) => rule.question_bindings.some((q) =>
      q.question_ref.asset_id.endsWith('_' + questionSuffix)))
      .flatMap((rule) => rule.applicable_subject_refs.map((ref) => [refKey(ref), ref] as const)));
    return choices.size === 1 ? [...choices.keys()][0] : undefined;
  };
  const person = findSubject('mask_absent');
  const vehicle = findSubject('wheel_on_tactile_paving');
  useEffect(() => () => request.current?.abort(), []);

  function resetResult() {
    request.current?.abort();
    setReply(undefined);
    setError('');
    setBusy(false);
  }

  function updateTargets(next: Target[]) {
    resetResult();
    setTargets(next);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    resetResult();
    const resolved = targets.map((row) => {
      const ref = subjects.find((subject) => refKey(subject) === row.subject);
      const coordinates = row.coordinates.trim().split(/[\s,，]+/);
      return {
        target_instance_id: row.id.trim(), subject_ref: ref, target_kind: row.kind,
        bbox: row.kind === 'OBJECT' ? coordinates.map(Number) : null,
        member_target_ids: row.kind === 'OBJECT_GROUP' ? coordinates : [],
      };
    });
    if (resolved.some((row) => !row.subject_ref || !row.target_instance_id || (row.bbox &&
      (row.bbox.length !== 4 || !row.bbox.every(Number.isFinite))))) {
      setError('请为每个目标填写 ID、精确主体和四个坐标。组目标填写成员 ID。');
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    try {
      const result = await scenes.simulateObservation({
        release_ref: bundle.source_snapshot_ref, bundle_digest: bundle.bundle_hash,
        include_input: true,
        assumptions: { ...dimensions, targets: resolved.map((row) => ({ ...row, subject_ref: row.subject_ref! })) },
      }, controller.signal);
      if (controller.signal.aborted) return;
      if (refKey(result.release_ref) !== refKey(bundle.source_snapshot_ref) || result.bundle_digest !== bundle.bundle_hash) {
        throw new Error('模拟回执的编译身份不一致。');
      }
      setReply(result);
    } catch (err) {
      if (!controller.signal.aborted) setError(String(err).includes('invalid_assumed_targets')
        ? '目标无法编排。请核对重复 ID、精确主体、原图尺寸、框边界及组成员。' : '无法读取此场景的模拟输入。');
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  const questionByKey = new Map(preview.question_groups.map((row) => [row.short_key, row.question_ref]));
  const shards = reply?.shards ?? [];
  const panel = <>
    <p>数据来源为下方假定定位结果。与目标主体匹配的编译规则视为已触发。模拟不发送模型请求，也不生成运行记录。</p>
    <form className="n04-simulation" onSubmit={(event) => void submit(event)}>
      <div className="n04-inputs">
        {(['width', 'height'] as const).map((field) => <label key={field}>{field === 'width' ? '假定原图宽' : '假定原图高'}
          <input type="number" min="1" required value={dimensions[field] || ''} onChange={(event) => {
            resetResult();
            setDimensions({ ...dimensions, [field]: Number(event.target.value) });
          }} /></label>)}
      </div>
      <div className="validation-row">
        <button type="button" className="soft-btn" disabled={!person || !vehicle} onClick={() => {
          setDimensions({ width: 1000, height: 800 });
          if (person && vehicle) updateTargets([
            { id: 'person-1', subject: person, coordinates: '100,100,200,300', kind: 'OBJECT' },
            { id: 'person-2', subject: person, coordinates: '300,100,400,300', kind: 'OBJECT' },
            { id: 'person-3', subject: person, coordinates: '500,100,600,300', kind: 'OBJECT' },
            { id: 'vehicle-1', subject: vehicle, coordinates: '200,400,600,600', kind: 'OBJECT' },
          ]);
        }}>填入三人一车示例</button>
        <button type="button" className="soft-btn" disabled={targets.length >= 200 || !subjects.length} onClick={() =>
          updateTargets([...targets, { id: '', subject: '', coordinates: '', kind: 'OBJECT' }])}>添加假定目标</button>
        {!!targets.length && <button type="button" className="soft-btn" onClick={() => updateTargets([])}>清空目标</button>}
      </div>
      {(!person || !vehicle) && <p className="validation-muted">当前编译未锁定唯一口罩主体及停车车辆主体。可手动选择目标。</p>}
      {targets.map((row, index) => {
        const update = (value: Partial<Target>) => updateTargets(targets.map((other, i) => i === index ? { ...other, ...value } : other));
        return <fieldset className="n04-inputs" key={index}>
          <legend>假定目标 {index + 1}</legend>
          <label>对象 ID<input required value={row.id} onChange={(e) => update({ id: e.target.value })} /></label>
          <label>适用主体<select required value={row.subject} onChange={(e) => update({ subject: e.target.value })}>
            <option value="">选择精确主体</option>
            {subjects.map((ref) => <option key={refKey(ref)} value={refKey(ref)}>{ref.asset_id}@{ref.version}</option>)}
          </select></label>
          <label>目标类型<select value={row.kind} onChange={(e) => update({ kind: e.target.value === 'OBJECT' ? 'OBJECT' : 'OBJECT_GROUP', coordinates: '' })}>
            <option value="OBJECT">对象</option><option value="OBJECT_GROUP">对象组</option>
          </select></label>
          <label>{row.kind === 'OBJECT' ? '原图框 x1,y1,x2,y2' : '成员 ID（逗号分隔）'}
            <input required value={row.coordinates} onChange={(e) => update({ coordinates: e.target.value })} /></label>
          <button type="button" className="soft-btn" onClick={() => updateTargets(targets.filter((_, i) => i !== index))}>移除目标 {index + 1}</button>
        </fieldset>;
      })}
      <button type="submit" className="primary-btn" disabled={busy}>{busy ? '正在模拟…' :
        preview.coordinate_catalog ? '生成分片模拟' : '生成联合输入模拟'}</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {reply && <div aria-live="polite">
      {reply.status === 'zero_tasks' && <p>零观察任务。没有生成分片。</p>}
      {reply.status === 'configuration_missing' && <p>缺少坐标分片工程配置。</p>}
      {reply.status === 'legacy_protocol' && (reply.historical_input ? <>
        <p>历史联合输入模拟。部署附加指令、原图、标注图和模型参数待输入。</p>
        <N04ModelInput payload={reply.historical_input} />
      </> : <p>锁定的历史渲染结构无法解析。可按实发归档核对。</p>)}
      {reply.status === 'planned' && <p>模拟结果 · {shards.length} 片 · 每片最多 {reply.max_targets_per_shard} 个目标</p>}
      {shards.map(({ mapping, task_text, model_input }) => <section key={mapping.ordinal} className="joint-question">
        <h4>分片 {mapping.ordinal + 1} · 模拟</h4>
        <p>模拟目标与模型题键</p>
        <ul>{mapping.owners.map((owner) => <li key={owner.i}>
          <strong>{owner.target_instance_id ? previewText(owner.target_instance_id) : '整图'} · i={owner.i}</strong>
          <ul>{owner.q.map((key) => {
            const ref = questionByKey.get(key);
            return <li key={key}><code>{key}</code>
              {ref && question && refKey(ref) === refKey(question) && <strong> · 本题</strong>}</li>;
          })}</ul>
        </li>)}</ul>
        {model_input ? <N04ModelInput payload={model_input} />
          : <details><summary>L3 本片任务 · 模型文本</summary><pre className="snippet-text">{previewText(task_text)}</pre></details>}
      </section>)}
    </div>}
  </>;
  return question ? panel : <details className="joint-observation preview">
    <summary>用假定目标模拟 N04 分片</summary>{panel}
  </details>;
}
