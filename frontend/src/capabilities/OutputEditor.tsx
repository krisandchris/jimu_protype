import { Plus, Trash2 } from 'lucide-react';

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
}: {
  text: string;
  write: (value: string) => void;
  tool: boolean;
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
      {rows?.map((row, i) => (
        <div className="field-form" key={i}>
          <label>
            字段标识
            <input
              aria-label={'字段标识 ' + (i + 1)}
              value={String(row[key] ?? '')}
              onChange={(e) => change(i, { [key]: e.target.value })}
            />
          </label>
          <label>
            {tool ? '字段说明' : '字段名称'}
            <input
              aria-label={'字段名称或说明 ' + (i + 1)}
              value={String(row[tool ? 'description' : 'name'] ?? '')}
              onChange={(e) => change(i, { [tool ? 'description' : 'name']: e.target.value })}
            />
          </label>
          <button
            aria-label={'移除字段 ' + (i + 1)}
            onClick={() => update(rows.filter((_, n) => n !== i))}
          >
            <Trash2 size={14} />
          </button>
        </div>
      ))}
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
