import { ScanText } from 'lucide-react';
import { assetRef } from '../api/workbench';
import type { CatalogAsset } from '../api/workbench';
import { EnumValueChips } from './EnumValueChips';
import { CharacterCount, ModelSnippetPreview } from './ModelSnippetPreview';
import { OutputEditor } from './OutputEditor';

type Question = Extract<CatalogAsset, { asset_type: 'question' }>;

export function QuestionTask({
  question, draft, description, setDescription, prompt, setPrompt, outputs, setOutputs, outputsChanged, promptChanged,
}: {
  question: Question;
  draft: boolean;
  description: string;
  setDescription: (text: string) => void;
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
      {draft ? <label className="edit-label">
        平台描述
        <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
      </label> : description && <p className="question-description">{description}</p>}
      <div className="observation-card">
        <h4>输出字段 <small>→ 生成模型取值 · 平台回包校验</small></h4>
        {draft ? <OutputEditor text={outputs} write={setOutputs} tool={false} observationDefinition={question.observation_definition} /> : (
          <div className="question-fields">
            {question.output_fields.map((field) => {
              const criterion = field.description ?? '';
              return <div className="question-field" key={field.field_key}>
                <div className="question-field-id">
                  <code>{field.field_key}</code>
                  <span>{field.data_type.kind} · {field.required ? '必填' : '选填'}</span>
                </div>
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
      <ModelSnippetPreview exact={assetRef(question)}
        draftFields={draft && outputsChanged ? outputs : undefined}
        draftPrompt={draft && promptChanged ? prompt : undefined}
        contractEditor={draft && <details>
          <summary>编辑草稿结构化提示词</summary>
          <p>保存并编译后，完整模板随激活问项发送。编排预览提取 task、instruction、instructions、sections 和 uncertainty 的文本。</p>
          <label className="edit-label">结构化提示词声明
            <textarea className="code-edit" rows={5} value={prompt} onChange={(e) => setPrompt(e.target.value)} />
          </label>
        </details>}
      />
    </section>
  );
}
