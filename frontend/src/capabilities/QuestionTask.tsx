import { ScanText } from 'lucide-react';
import { assetRef } from '../api/workbench';
import type { CatalogAsset } from '../api/workbench';
import { EnumValueChips } from './EnumValueChips';
import { CharacterCount, ModelSnippetPreview } from './ModelSnippetPreview';
import { OutputEditor } from './OutputEditor';
import { fieldRules } from './model';

type Question = Extract<CatalogAsset, { asset_type: 'question' }>;

export function QuestionTask({
  question, draft, description, setDescription, definition, setDefinition, prompt, setPrompt, outputs, setOutputs, outputsChanged, promptChanged,
}: {
  question: Question;
  draft: boolean;
  description: string;
  setDescription: (text: string) => void;
  definition: string;
  setDefinition: (text: string) => void;
  prompt: string;
  setPrompt: (text: string) => void;
  outputs: string;
  setOutputs: (text: string) => void;
  outputsChanged: boolean;
  promptChanged: boolean;
}) {
  return (
    <section className="observation-task" aria-label="观察任务">
      <h3><ScanText aria-hidden="true" /> 观察任务</h3>
      <div className="observation-card">
        {draft ? <label className="edit-label">任务描述
          <textarea rows={3} value={definition} onChange={(e) => setDefinition(e.target.value)} />
        </label> : <><h4>任务描述</h4><p className="criterion-text">{definition || '暂无任务描述。'}</p></>}
        <p>写清观察判据及不可判边界。输出格式由字段契约负责。</p>
      </div>
      {draft && <details><summary>编辑平台描述</summary><label className="edit-label">
        平台描述
        <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
      </label></details>}
      <div className="observation-card">
        <h4>输出契约 <small>模型取值 · 平台回包校验</small></h4>
        {draft ? <OutputEditor text={outputs} write={setOutputs} tool={false} observationDefinition={definition} /> : (
          <div className="question-fields">
            {question.output_fields.map((field) => {
              const criterion = field.description ?? '';
              return <div className="question-field" key={field.field_key}>
                <div className="question-field-id">
                  <strong>{field.name.trim() || field.field_key}</strong>
                  {field.name.trim() && field.name !== field.field_key && <code>{field.field_key}</code>}
                </div>
                <p className="question-field-rules">
                  {field.data_type.kind} · {fieldRules(field)}
                </p>
                {field.data_type.kind === 'enum' && <EnumValueChips values={field.data_type.values} />}
                <div className="criterion-meta"><span>字段说明 <small>· 宿主输出字段声明</small></span>
                  <CharacterCount count={Array.from(criterion).length} /></div>
                <p className="criterion-text">{criterion.trim() ? criterion
                  : question.observation_definition.trim() ? '编排预览沿用题级观察定义，正文在题级指引区计一次。'
                    : '字段说明与题级观察定义均为空。'}</p>
              </div>;
            })}
          </div>
        )}
      </div>
      <ModelSnippetPreview exact={assetRef(question)} countInSummary
        draftFields={draft && outputsChanged ? outputs : undefined}
        draftPrompt={draft && promptChanged ? prompt : undefined}
        draftDefinition={draft && definition !== question.observation_definition ? definition : undefined}
      />
      {draft && <details>
        <summary>编辑草稿结构化提示词</summary>
        <p>业务指引支持 task、instruction、instructions、inspection_criteria、sections、uncertainty 和 text。填入字符串或有序字符串数组，sections 也支持带 text 的对象。</p>
        <p>管理说明放入 editor_notes 或 metadata。编排预览会指出未识别字段和格式问题。</p>
        <label className="edit-label">结构化提示词声明
          <textarea className="code-edit" rows={5} value={prompt} onChange={(e) => setPrompt(e.target.value)} />
        </label>
      </details>}
    </section>
  );
}
