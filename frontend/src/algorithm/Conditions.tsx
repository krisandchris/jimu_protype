import { Plus, X } from 'lucide-react';
import { binary, children, condition, enumCondition, fieldKey, negate, nodeLabel, testFact } from './ast';
import type { ConditionField, Join, Node } from './ast';

type Fields = ConditionField[];

export function FactInput({ node, fields, update, label }: {
  node: Node; fields: Fields; update: (node: Node) => void; label: string;
}) {
  const enumeration = enumCondition(node);
  const info = testFact(enumeration?.fact ?? node);
  const ref = info?.observation;
  if (!ref) return <code>{nodeLabel(node)}</code>;
  const key = fieldKey(ref.question_ref, ref.field_key);
  const current = fields.find((f) => f.key === key);
  return <>
    <select aria-label={label} value={key} onChange={(e) => {
      const field = fields.find((f) => f.key === e.target.value);
      if (field) update(info.negative && !field.enumValues ? negate(field.node) : condition(field));
    }}>
      {!fields.some((f) => f.key === key) && <option value={key}>{ref.field_key}（断点）</option>}
      {fields.map((f) => <option key={f.key} value={f.key}>{f.name}</option>)}
    </select>
    {enumeration ? <select aria-label={label + '期望值'} value={enumeration.value}
      onChange={(e) => { if (current) update(condition(current, e.target.value)); }}>
      {!current?.enumValues?.includes(enumeration.value) && <option>{enumeration.value}</option>}
      {current?.enumValues?.map((value) => <option key={value}>{value}</option>)}
    </select> : <select aria-label={label + '期望值'} value={String(!info.negative)}
      onChange={(e) => update(e.target.value === 'true' ? info.test : negate(info.test))}>
      <option value="true">是 (true)</option>
      <option value="false">否 (false)</option>
    </select>}
  </>;
}

export function Conditions({ node, fields, update, remove }: {
  node: Node; fields: Fields; update: (node: Node) => void; remove?: () => void;
}) {
  const join = node.node_type === 'binary' && (node.operator === 'and' || node.operator === 'or')
    ? node : undefined;
  return <div className={join ? 'condition-group' : 'condition-row'}>
    {join && (join.operator === 'and' || join.operator === 'or') ? <>
      <div className="condition-join">
        <select aria-label="条件组合" value={join.operator} onChange={(e) =>
          update({ ...join, operator: e.target.value as Join })}>
          <option value="and">AND · 全部满足</option>
          <option value="or">OR · 任一满足</option>
        </select>
      </div>
      <Conditions node={join.left} fields={fields} update={(left) => update({ ...join, left })}
        remove={() => update(join.right)} />
      <Conditions node={join.right} fields={fields} update={(right) => update({ ...join, right })}
        remove={() => update(join.left)} />
    </> : <><FactInput node={node} fields={fields} update={update} label="条件字段" />
      {remove && fields.some((field) => field.enumValues) &&
        <AddCondition node={node} fields={fields} update={update} nested />}</>}
    {remove && <button type="button" className="icon-btn" aria-label={'删除条件 ' + nodeLabel(node)} onClick={remove}><X size={14} /></button>}
  </div>;
}

export function AddCondition({ node, fields, update, nested = false }: {
  node: Node; fields: Fields; update: (node: Node) => void; nested?: boolean;
}) {
  return <button type="button" className="action" disabled={!fields.length} onClick={() =>
    update(binary(nested ? 'or' : 'and', node, condition(fields.find((f) => f.key !== fieldOf(node)) ?? fields[0])))}>
    <Plus size={14} /> {nested ? '添加同组条件' : '添加条件'}
  </button>;
}

function fieldOf(node: Node) {
  const ref = testFact(enumCondition(node)?.fact ?? node)?.observation;
  return ref && fieldKey(ref.question_ref, ref.field_key);
}

export function AstTree({ node, paths }: { node: Node; paths: Set<string> }) {
  const nodes = children(node);
  return <li>
    <div className="ast-node" data-broken={paths.has(node.source_path)}>
      <strong>{nodeLabel(node)}</strong><code>{node.source_path}</code>
    </div>
    {nodes.length > 0 && <ul>{nodes.map((child) =>
      <AstTree key={child.source_path} node={child} paths={paths} />)}</ul>}
  </li>;
}
