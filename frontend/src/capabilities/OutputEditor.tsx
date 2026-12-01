import { Plus, Trash2 } from 'lucide-react';
import { EnumValueChips } from './EnumValueChips';
import { CharacterCount } from './ModelSnippetPreview';
import { fieldRules } from './model';

type FieldDraft = Record<string, unknown>;
function isField(value: unknown): value is FieldDraft {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}
function fieldRows(text: string): FieldDraft[] | null {
  try {
    const value: unknown = JSON.parse(text);
    return Array.isArray(value) && value.every(isField) ? value : null;
  } catch {
    return null;
  }
}

/** Form inputs and the advanced JSON editor share one unsaved document. */
export function OutputEditor({
  text,
  write,
  tool,
  observationDefinition,
}: {
  text: string;
  write: (value: string) => void;
  tool: boolean;
  observationDefinition?: string;
}) {
  const rows = fieldRows(text),
    key = tool ? 'fact_key' : 'field_key';
  function update(next: FieldDraft[]) {
    write(JSON.stringify(next, null, 2));
  }
  function change(i: number, patch: FieldDraft) {
    if (rows) update(rows.map((r, n) => (i === n ? { ...r, ...patch } : r)));
  }
  return (
    <div className="field-editor">
      {rows?.map((row, i) => {
        const type = isField(row.data_type) ? row.data_type : {};
        const enumValues = Array.isArray(type.values) ? type.values.filter((value): value is string => typeof value === 'string') : [];
        const criterion = typeof row.description === 'string' ? row.description : '';
        return <div className={tool ? undefined : 'question-field'} key={i}>
        <div className="field-form">
          <label>
            {tool ? '字段说明' : '字段名称'}
            <input
              aria-label={'字段名称或说明 ' + (i + 1)}
              value={String(row[tool ? 'description' : 'name'] ?? '')}
              onChange={(e) => change(i, { [tool ? 'description' : 'name']: e.target.value })}
            />
          </label>
          <label>
            字段标识
            <input
              aria-label={'字段标识 ' + (i + 1)}
              value={String(row[key] ?? '')}
              onChange={(e) => change(i, { [key]: e.target.value })}
            />
          </label>
          <button
            aria-label={'移除字段 ' + (i + 1)}
            onClick={() => update(rows.filter((_, n) => n !== i))}
          >
            <Trash2 size={14} />
          </button>
        </div>
        {!tool && <>
          <p className="question-field-rules">{fieldRules(row)}</p>
          {(type.kind === 'enum' || type.kind === 'boolean') && <label className="edit-label">
            字段类型
            <select aria-label={'字段类型 ' + (i + 1)} value={type.kind} onChange={(event) => change(i, {
              data_type: event.target.value === 'enum' ? { kind: 'enum', values: [] } : { kind: 'boolean' },
              enum_values: [],
            })}>
              <option value="boolean">boolean</option>
              <option value="enum">enum</option>
            </select>
          </label>}
          {type.kind === 'enum' && <EnumValueChips values={enumValues} change={(values) => change(i, {
            data_type: { ...type, values }, enum_values: values,
          })} />}
          <label className="edit-label">
            <span className="criterion-meta"><span>字段说明 <small>· 输入字数</small></span>
              <CharacterCount count={Array.from(criterion).length} /></span>
            <textarea rows={2} aria-label={'判据 ' + (i + 1)} placeholder="写下可见依据与取值条件"
              value={criterion} onChange={(event) => change(i, { description: event.target.value })} />
            {!criterion.trim() && <span className="observation-fallback">
              {observationDefinition?.trim() ? '编排预览沿用题级观察定义，正文在题级指引区计一次。'
                : '字段说明与题级观察定义均为空。'}
            </span>}
          </label>
        </>}
        </div>;
      })}
      {rows && (
        <button
          className="soft-btn"
          onClick={() =>
            update([
              ...rows,
              tool
                ? { fact_key: '', description: '', data_type: { kind: 'boolean' } }
                : {
                    field_key: '',
                    name: '',
                    required: true,
                    unknown_allowed: true,
                    data_type: { kind: 'boolean' },
                  },
            ])
          }
        >
          <Plus />
          新增输出字段
        </button>
      )}
      <details>
        <summary>编辑完整字段声明 JSON</summary>
        <label className="edit-label">
          字段声明 JSON
          <textarea
            className="code-edit"
            rows={8}
            value={text}
            onChange={(e) => write(e.target.value)}
          />
        </label>
      </details>
    </div>
  );
}
