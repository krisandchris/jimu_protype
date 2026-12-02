import type { Schema } from '../api/workbench';
import { objectFields, previewText, schemaPreview, strings } from '../previewFields';
import type { PreviewValue } from '../previewFields';

type Detail = Schema['ArchivedObservationDetail'];
type InputPart = { kind: 'original' | 'marked' } | { kind: 'text'; text: string };
type Message = { role: 'system' | 'user'; parts: InputPart[] };
type N04InputModel = { messages: Message[]; guided?: PreviewValue; responseFormat?: string };

export function InputText({ label, text }: { label: string; text: string }) {
  return <pre className="snippet-text n04-input-text" tabIndex={0} role="region" aria-label={label}><code>{text}</code></pre>;
}

function textProjection(text: string, kind: 'catalog' | 'tasks' | 'historical') {
  const split = text.indexOf('\n');
  if (split < 0 && kind !== 'tasks') return previewText(text);
  const prefix = kind === 'tasks' ? '' : previewText(text.slice(0, split + 1));
  const data = kind === 'tasks' ? text : text.slice(split + 1);
  try {
    const value: unknown = JSON.parse(data);
    if (kind === 'catalog') return prefix + JSON.stringify(Object.fromEntries(Object.entries(objectFields(value))
      .filter(([key, row]) => /^Q[0-9]{6,}$/.test(key) && typeof objectFields(row).target === 'string')
      .map(([key, row]) => {
        const item = objectFields(row);
        return [key, { target: previewText(String(item.target)), output: strings(item.output) }];
      })));
    if (kind === 'tasks' && Array.isArray(value)) return JSON.stringify(value.map((item) => {
      const { i, box, q } = objectFields(item);
      return { i: typeof i === 'number' ? i : null, box: Array.isArray(box) ? box.filter((n) => typeof n === 'number') : null,
        q: strings(q).filter((key) => /^Q[0-9]{6,}$/.test(key)) };
    }));
    if (kind === 'historical') {
      const fields = objectFields(value);
      const v1 = Array.isArray(fields.prompt_assets);
      const questions = Array.isArray(fields.questions) ? fields.questions.map((value) => {
        const q = objectFields(value);
        const output_fields = Array.isArray(q.output_fields)
          ? q.output_fields.map((field) => historicalField(field, v1)) : [];
        return { question_index: typeof q.question_index === 'number' ? q.question_index : undefined,
          output_fields, ...(v1 ? {
            observation_definition: typeof q.observation_definition === 'string' ? previewText(q.observation_definition) : undefined,
            prompt_template: historicalPrompt(q.prompt_template),
            target_kinds: strings(q.target_kinds),
          } : { guidance: strings(q.guidance) }) };
      }) : [];
      return prefix + JSON.stringify({
        tasks: Array.isArray(fields.tasks) ? fields.tasks.map((value) => {
          const { target_index, question_index } = objectFields(value);
          return { target_index: typeof target_index === 'number' ? target_index : undefined,
            question_index: typeof question_index === 'number' ? question_index : undefined };
        }) : [],
        marks: Array.isArray(fields.marks) ? fields.marks.map((value) => {
          const { target_index, label, bbox, members } = objectFields(value);
          return { target_index: typeof target_index === 'number' ? target_index : undefined,
            label: wireText(label), bbox: wireBox(bbox),
            members: Array.isArray(members) ? members.map((member) => {
              const { label, bbox } = objectFields(member);
              return { label: wireText(label), bbox: wireBox(bbox) };
            }) : [] };
        }) : [],
        questions, ...(v1 ? {
          prompt_assets: (fields.prompt_assets as unknown[]).map((asset) => ({
            prompt: historicalPrompt(objectFields(asset).prompt),
          })),
        } : { guidance: strings(fields.guidance) }),
      }, null, 2);
    }
  } catch {
    return kind === 'historical' ? prefix + '历史任务载荷无法解析。' : '模型输入投影无法解析。';
  }
  return '模型输入投影无法解析。';
}

const promptKeys = new Set(['task', 'instruction', 'instructions', 'inspection_criteria', 'sections', 'uncertainty', 'text']);

const wireText = (value: unknown) => typeof value === 'string' ? previewText(value) : undefined;
const wireBox = (value: unknown) => Array.isArray(value) && value.every((v) => typeof v === 'number') ? value : null;

function historicalPrompt(value: unknown): Record<string, PreviewValue> {
  const result: Record<string, PreviewValue> = {};
  for (const [key, item] of Object.entries(objectFields(value))) {
    if (!promptKeys.has(key)) continue;
    const section = (entry: unknown) => wireText(entry) ?? (
      key === 'sections' && typeof objectFields(entry).text === 'string'
        ? { text: previewText(String(objectFields(entry).text)) } : undefined
    );
    if (Array.isArray(item)) result[key] = item.flatMap((entry): PreviewValue[] => {
      const text = section(entry);
      return text === undefined ? [] : [text];
    });
    else {
      const text = section(item);
      if (text !== undefined) result[key] = text;
    }
  }
  return result;
}

function historicalType(value: unknown): PreviewValue {
  const fields = objectFields(value);
  const result: Record<string, PreviewValue> = {};
  for (const key of ['kind', 'geometry_kind', 'coordinate_system']) {
    const text = wireText(fields[key]);
    if (text !== undefined) result[key] = text;
  }
  for (const key of ['minimum', 'maximum', 'min_length', 'max_length', 'min_items', 'max_items']) {
    const bound = fields[key];
    if (typeof bound === 'number' || bound === null) result[key] = bound;
  }
  if (Array.isArray(fields.values)) result.values = strings(fields.values);
  if (fields.kind === 'array') result.items = historicalType(fields.items);
  if (fields.kind === 'object' && Array.isArray(fields.fields)) {
    result.fields = fields.fields.map((child) => historicalField(child, false));
  }
  return result;
}

function historicalField(value: unknown, v1: boolean): PreviewValue {
  const field = objectFields(value);
  const result: Record<string, PreviewValue> = {};
  for (const key of ['field_key', ...(v1 ? ['name'] : []), 'description']) {
    const text = wireText(field[key]);
    if (text !== undefined) result[key] = text;
  }
  for (const key of ['required', 'nullable', 'unknown_allowed']) {
    const flag = field[key];
    if (typeof flag === 'boolean') result[key] = flag;
  }
  if ('value_type' in field) result.value_type = historicalType(field.value_type);
  if (Array.isArray(field.nested_fields)) result.nested_fields = field.nested_fields.map((child) => historicalField(child, v1));
  return result;
}

function modelInput(payload: Record<string, unknown>): N04InputModel {
  const guided = objectFields(payload.structured_outputs).json;
  const responseFormat = objectFields(payload.response_format).type;
  const messages: Message[] = [];
  if (Array.isArray(payload.messages)) for (const item of payload.messages) {
    const { role, content } = objectFields(item);
    if (role !== 'system' && role !== 'user') continue;
    const parts: InputPart[] = [];
    if (typeof content === 'string') parts.push({ kind: 'text', text: textProjection(content, 'catalog') });
    if (Array.isArray(content)) {
      let images = 0;
      for (const value of content) {
        const part = objectFields(value);
        if (part.type === 'image_url') parts.push({ kind: images++ === 0 ? 'original' : 'marked' });
        else if (part.type === 'text' && typeof part.text === 'string') {
          parts.push({ kind: 'text', text: textProjection(part.text, guided !== undefined ? 'tasks' : 'historical') });
        }
      }
    }
    messages.push({ role, parts });
  }
  return { messages, guided: guided === undefined ? undefined : schemaPreview(guided),
    responseFormat: typeof responseFormat === 'string' ? previewText(responseFormat) : undefined };
}

export function N04ModelInput({ payload, detail }: { payload: Record<string, unknown>; detail?: Detail }) {
  const model = modelInput(payload);
  return <div className="n04-wire">
    <p>模型输入展示投影 · 按消息与附件原顺序 · 已隐藏治理信息</p>
    {model.messages.map(({ role, parts }, index) => <section className="n04-wire-message" key={index}>
      <h4>{index + 1}. {role}{role === 'system' && ' · L1 固定指令与 L2 问题目录'}</h4>
      <ol>{parts.map((part, partIndex) => part.kind === 'text' ? <li key={partIndex}>
        <strong>{role === 'system' ? '消息文本' : model.guided ? 'L3 本片动态任务' : '历史模型输入文本'}</strong>
        <InputText label="消息内容" text={part.text} />
      </li> : <li key={partIndex}>
        <strong>{part.kind === 'original' ? '原图' : '历史标注图'}</strong>
        {part.kind === 'original' ? (detail?.image
          ? <img src={detail.image} alt="此尝试的归档原图" loading="lazy" />
          : <p>{detail ? '原图附件缺失或未通过校验。' : '原图待输入。实发时在此位置附加原始图像。'}</p>)
          : <p>{detail ? '此位置为历史原图的同坐标标注附件。' : '标注附件需由实际原图和定位生成。'}</p>}
      </li>)}</ol>
    </section>)}
    {model.guided !== undefined ? <details className="n04-wire-message">
      <summary>请求携带的 Guided Schema · structured_outputs.json</summary>
      <InputText label="Guided Schema" text={JSON.stringify(model.guided, null, 2)} />
    </details> : model.responseFormat && <p>历史协议返回约束 · {model.responseFormat}</p>}
    {detail && <details><summary>技术元数据</summary>
      <p>原图摘要 <code>{detail.image_digest}</code></p>
      <InputText label="已校验出站载荷归档 · 附件以摘要代替" text={JSON.stringify(payload, null, 2)} />
    </details>}
  </div>;
}
