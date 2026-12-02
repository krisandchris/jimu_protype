const governance = /\b(?:content_hash|sha256|asset_id|asset_type|(?:[a-z]+_)*version|lifecycle_status|metadata|subject_id|parent_subject_id|created_at|updated_at|source_path|source_ast_path|(?:[a-z]+_)*(?:digest|hash)|(?:[a-z]+_)*(?:asset|deployment|execution|attempt|bundle|policy|profile|template|node|renderer|model|rule)_id)\b/i;
const addresses = /(?:[a-z0-9-]+:)*sha256:[a-f0-9]{64}|(?<![a-f0-9])[a-f0-9]{64}(?![a-f0-9])/gi;
const hiddenKey = (key: string) => previewText(key) !== key;

export function previewText(text: string): string {
  return text.replace(addresses, '〔技术引用〕').replace(new RegExp(governance.source, 'gi'), '〔技术字段〕');
}

export function objectFields(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown> : {};
}

export function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string' && !!item.trim()).map(previewText) : [];
}

export type PreviewValue = string | number | boolean | null | PreviewValue[] | { [name: string]: PreviewValue };

// For declared tool argument templates and AST literals, keys are application inputs.
export function previewValue(value: unknown): PreviewValue {
  if (typeof value === 'string') return previewText(value);
  if (typeof value === 'number' || typeof value === 'boolean' || value === null) return value;
  if (Array.isArray(value)) return value.map(previewValue);
  return Object.fromEntries(Object.entries(objectFields(value))
    .filter(([key]) => !hiddenKey(key))
    .map(([key, child]) => [key, previewValue(child)]));
}

const scalarSchemaKeys = [
  'type', 'title', 'description', 'enum', 'const', 'default', 'required', 'minimum', 'maximum',
  'exclusiveMinimum', 'exclusiveMaximum', 'minLength', 'maxLength', 'minItems', 'maxItems',
  'minProperties', 'maxProperties', 'pattern', 'format', 'multipleOf', 'uniqueItems', 'nullable',
] as const;
const childSchemaKeys = ['items', 'additionalProperties', 'not', 'contains', 'propertyNames'] as const;
const listSchemaKeys = ['prefixItems', 'allOf', 'anyOf', 'oneOf'] as const;

export function schemaPreview(value: unknown): PreviewValue {
  if (typeof value === 'boolean') return value;
  const fields = objectFields(value);
  const result: Record<string, PreviewValue> = {};
  for (const key of scalarSchemaKeys) {
    if (key in fields) {
      result[key] = key === 'required'
        ? (Array.isArray(fields[key]) ? fields[key].filter((item): item is string =>
          typeof item === 'string' && !hiddenKey(item)) : [])
        : previewValue(fields[key]);
    }
  }
  for (const key of childSchemaKeys) if (key in fields) result[key] = schemaPreview(fields[key]);
  for (const key of listSchemaKeys) {
    const child = fields[key];
    if (Array.isArray(child)) result[key] = child.map(schemaPreview);
  }
  for (const key of ['properties', 'patternProperties'] as const) {
    if (!(key in fields)) continue;
    result[key] = Object.fromEntries(Object.entries(objectFields(fields[key]))
      .filter(([name]) => !hiddenKey(name))
      .map(([name, schema]) => [name, schemaPreview(schema)]));
  }
  return result;
}
