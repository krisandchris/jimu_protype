import { useId } from 'react';
import { ScanText } from 'lucide-react';
import type { CatalogAsset } from '../api/workbench';
import { pretty } from './model';
import { OutputEditor } from './OutputEditor';

type Question = Extract<CatalogAsset, { asset_type: 'question' }>;

function readPrompt(text: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(text);
    return value && typeof value === 'object' && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

function promptLabel(key: string) {
  if (key === 'task') return '任务指引';
  if (key === 'uncertainty') return '不可判时的观察指引';
  return key;
}

function FieldConstraints({ field }: { field: Question['output_fields'][number] }) {
  const type = field.data_type;
  return (
    <div className="observation-field-constraints">
      <div>{field.required ? '必填' : '选填'} · {field.nullable ? '允许空值' : '禁止空值'}</div>
      <div>{field.unknown_allowed !== false ? '允许 unknown' : '禁止 unknown'}</div>
      {type.kind === 'enum' && <div>合法值 <code>{JSON.stringify(type.values)}</code></div>}
      {type.kind !== 'enum' && Object.entries(type).some(([key, value]) => key !== 'kind' && value != null) && (
        <details>
          <summary>查看类型约束</summary>
          <pre>{pretty(type)}</pre>
          {!!field.nested_fields?.length && <pre>{pretty(field.nested_fields)}</pre>}
        </details>
      )}
    </div>
  );
}

export function QuestionTask({
  question,
  draft,
  description,
  setDescription,
  prompt,
  setPrompt,
  outputs,
  setOutputs,
}: {
  question: Question;
  draft: boolean;
  description: string;
  setDescription: (text: string) => void;
  prompt: string;
  setPrompt: (text: string) => void;
  outputs: string;
  setOutputs: (text: string) => void;
}) {
  const id = useId();
  const template = draft ? readPrompt(prompt) : question.structured_prompt;
  const lines = Object.entries(template ?? {}).filter(
    (entry): entry is [string, string] => typeof entry[1] === 'string',
  );
  if (draft && template && !Object.hasOwn(template, 'task')) lines.unshift(['task', '']);

  return (
    <section className="observation-task" aria-labelledby={id}>
      <h3 id={id}>
        <ScanText aria-hidden="true" />
        观察任务
      </h3>
      <div>
        <h4>观察什么</h4>
        <p>{question.observation_definition}</p>
        {draft ? (
          <label className="edit-label">
            描述
            <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
          </label>
        ) : <p>{description}</p>}
      </div>
      <div>
        <h4>怎么看</h4>
        {lines.map(([key, value]) => (
          draft ? (
            <label className="edit-label" key={key}>
              {promptLabel(key)}
              <textarea
                rows={2}
                aria-describedby={id + '-prompt-note'}
                value={value}
                onChange={(e) => setPrompt(pretty({ ...template, [key]: e.target.value }))}
              />
            </label>
          ) : <p className="observation-prompt-line" key={key}>{value}</p>
        ))}
        <p id={id + '-prompt-note'} className="observation-help">
          N04 会随任务提示词读取本版本的输出字段约束。字段说明在下方维护。
        </p>
        <details>
          <summary>结构化提示词 JSON</summary>
          {draft ? (
            <label className="edit-label">
              结构化提示词 JSON
              <textarea
                className="code-edit"
                rows={5}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
              />
            </label>
          ) : <pre className="codebox">{prompt}</pre>}
        </details>
      </div>
      <div>
        <h4>输出字段</h4>
        {draft ? <OutputEditor text={outputs} write={setOutputs} tool={false} /> : (
          <table className="fields-table">
            <thead>
              <tr>
                <th scope="col">字段标识</th>
                <th scope="col">类型</th>
                <th scope="col">字段说明与约束</th>
              </tr>
            </thead>
            <tbody>
              {question.output_fields.map((field) => (
                <tr key={field.field_key}>
                  <td><code>{field.field_key}</code></td>
                  <td><span>{field.data_type.kind}</span></td>
                  <td>
                    {field.description || field.name}
                    <FieldConstraints field={field} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
