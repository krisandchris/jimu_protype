import { useState } from 'react';
import type { ReactNode } from 'react';
import { refKey } from '../algorithm/ast';
import { questionInputs, scenes } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { SegmentedControl } from '../components';
import { usePreviewRead } from '../usePreviewRead';
import { SimulationForm } from '../validation/ObservationSimulation';
import { N04ModelInput } from './N04ModelInput';
import { ObservationCatalog } from '../validation/SceneNodePreviews';
import { ModelSnippetPreview } from './ModelSnippetPreview';
import { singleAnswerError } from './SingleAnswerQuestion';
import type { SingleAnswer } from './SingleAnswerQuestion';
import { N04QuestionArchive } from './N04QuestionArchive';

type Ref = Schema['AssetVersionRef'];
type LegacyDraft = { draftFields?: string; draftPrompt?: string; draftDefinition?: string };

export function N04ReadError({ error }: { error: string }) {
  return <p role="alert">{/^Error: HTTP (401|403)/.test(error) ? '当前账号无权读取此来源。'
    : error.includes('question_not_in_deployment') ? '部署未锁定此精确问题版本。'
      : /^Error: HTTP 404/.test(error) ? '选定来源不存在或不在当前可读范围内。'
        : '此来源暂时无法读取或未通过校验。'}</p>;
}

export function N04InputPreview({ exact, observation, legacy = false, draft = false, legacyDraft }: {
  exact?: Ref; observation?: SingleAnswer; legacy?: boolean; draft?: boolean; legacyDraft?: LegacyDraft;
}) {
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<'simulation' | 'archive'>('simulation');
  return <details className="preview n04-question-preview" onToggle={(event) => {
    if (event.target === event.currentTarget) setOpen(event.currentTarget.open);
  }}>
    <summary>N04 输入预览</summary>
    {open && <div className="n04-preview-body">
      <SegmentedControl label="N04 输入来源" value={mode} select={setMode} options={[
        { value: 'simulation', label: '场景模拟' }, { value: 'archive', label: '实发归档' },
      ]} />
      {mode === 'simulation' ? (exact && !observation
        ? (legacyDraft ? <HistoricalDraft exact={exact} draft={legacyDraft} />
          : <SavedSimulation exact={exact} legacy={legacy} />)
        : observation && <SinglePreview exact={exact} observation={observation} />)
        : exact && !draft && !observation
          ? <N04QuestionArchive exact={exact} />
          : <p>草稿模拟使用当前编辑内容。实发归档仅可按曾部署的精确版本查阅。</p>}
    </div>}
  </details>;
}

function HistoricalDraft({ exact, draft }: { exact: Ref; draft: LegacyDraft }) {
  const [version, setVersion] = useState<'1' | '2'>();
  const key = JSON.stringify([exact, draft, version]);
  const reply = usePreviewRead(key, async (signal) => questionInputs.historicalDraft({
    ref: exact, wire_version: version,
    draft_fields: draft.draftFields === undefined ? undefined : JSON.parse(draft.draftFields),
    draft_prompt: draft.draftPrompt === undefined ? undefined : JSON.parse(draft.draftPrompt),
    draft_definition: draft.draftDefinition,
  }, signal), 250);
  const result = reply?.data;
  const [available, setAvailable] = useState<('1' | '2')[]>();
  const versions = result?.compiled_versions ?? available;
  return <>
    <p>未保存的历史工作副本。原图、标注图、激活任务、部署参数和提示资产待输入。</p>
    {versions && <N04Select label="历史渲染结构" value={version ?? result?.wire_version ?? ''}
      change={(choice) => {
        setAvailable(versions);
        if (choice === '1' || choice === '2') setVersion(choice);
      }}>
      {(versions.length ? versions : ['1', '2']).map((value) =>
        <option key={value} value={value}>历史 v{value}</option>)}
    </N04Select>}
    {reply?.error && <p role="alert">无法预览此工作副本，请核对草稿字段与提示格式。</p>}
    {!reply && <p role="status">正在生成历史消息结构…</p>}
    {result && <>
      <p>{result.compiled_versions.length
        ? '渲染结构来源于此精确版本的编译配置。'
        : '未绑定历史渲染器。按所选历史结构演练。'}</p>
      <N04ModelInput payload={result.request} />
    </>}
  </>;
}

function SavedSimulation({ exact, legacy }: { exact: Ref; legacy: boolean }) {
  const reply = usePreviewRead(refKey(exact), (signal) => questionInputs.scenes(exact, signal));
  const [scene, setScene] = useState('');
  const chosen = reply?.data?.find((row) => row.bundle_digest === scene);
  return <>
    {reply?.error && <N04ReadError error={reply.error} />}
    {!reply && <p role="status">正在查找包含此精确版本的场景…</p>}
    {reply?.data && (reply.data.length ? <label className="edit-label">场景发布与编译版本
      <select value={scene} onChange={(event) => setScene(event.target.value)}>
        <option value="">{legacy ? '选择历史场景' : '单题演练 · 假定对象'}</option>
        {reply.data.map((row, index) => <option key={row.bundle_digest} value={row.bundle_digest}>
          {row.release_ref.asset_id}@{row.release_ref.version} · 编译配置 {index + 1}
        </option>)}
      </select>
    </label> : <p>没有已编译场景包含此精确问题版本。</p>)}
    {chosen ? <SceneSimulation key={chosen.bundle_digest} choice={chosen} exact={exact} />
      : legacy ? <><p>历史问题使用原图和标注图组成的历史请求。选择历史场景查看编译输入，或在实发归档中查看原始消息。</p>
        <ModelSnippetPreview exact={exact} compact defaultOpen /></>
        : <SinglePreview exact={exact} />}
  </>;
}

function SceneSimulation({ choice, exact }: { choice: Schema['SceneChoice']; exact: Ref }) {
  const reply = usePreviewRead(choice.bundle_digest, (signal) => scenes.compiledPreview({
    release_ref: choice.release_ref, bundle_digest: choice.bundle_digest,
  }, signal));
  if (reply?.error) return <N04ReadError error={reply.error} />;
  if (!reply?.data) return <p role="status">正在核对场景编译版本…</p>;
  const { bundle, observation } = reply.data;
  if (bundle.bundle_hash !== choice.bundle_digest || refKey(bundle.source_snapshot_ref) !== refKey(choice.release_ref)
      || !observation.question_groups.some((row) => refKey(row.question_ref) === refKey(exact))) {
    return <p role="alert">场景、编译版本与问题身份校验失败。</p>;
  }
  const manifest = bundle.engineering_manifest;
  if (!('graph' in manifest)) return <p>此编译缺少图工程配置。</p>;
  return <>
    {!observation.coordinate_catalog && <ObservationCatalog observation={observation} />}
    <SimulationForm bundle={bundle} manifest={manifest} preview={observation} question={exact} />
  </>;
}

function SinglePreview({ exact, observation }: { exact?: Ref; observation?: SingleAnswer }) {
  const invalid = observation && singleAnswerError(observation);
  const key = JSON.stringify({ exact, observation });
  return invalid ? <p>{invalid}</p> : <SingleRequest key={key} requestKey={key} exact={exact} observation={observation} />;
}

function SingleRequest({ exact, observation, requestKey }: {
  exact?: Ref; observation?: SingleAnswer; requestKey: string;
}) {
  const reply = usePreviewRead(requestKey, (signal) => questionInputs.single({ ref: exact, observation }, signal), observation ? 250 : 0);
  return <>
    <p>{observation ? '未保存草稿 · ' : '精确版本 · '}单题演练 · 假定原图 1000 × 800、对象框 [100, 100, 500, 700]。题键仅用于此演练。</p>
    <p>原图和部署模型待输入。模拟不会调用模型或生成运行记录。</p>
    {reply?.error && <N04ReadError error={reply.error} />}
    {!reply && <p role="status">正在生成单题请求预览…</p>}
    {reply?.data?.source === (observation ? 'unsaved_draft' : 'saved_question') && reply.data.request
      && <N04ModelInput payload={reply.data.request} />}
  </>;
}

export function N04Select({ label, value, change, children }: {
  label: string; value: string; change: (value: string) => void; children: ReactNode;
}) {
  return <label className="edit-label">{label}<select value={value} onChange={(event) => change(event.target.value)}>
    {children}
  </select></label>;
}
