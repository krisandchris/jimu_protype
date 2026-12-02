import { assetRef } from '../api/workbench';
import type { CatalogAsset, Schema } from '../api/workbench';

export type Rule = Extract<CatalogAsset, { asset_type: 'rule' }>;
export type Question = Extract<CatalogAsset, { asset_type: 'question' }>;
export type Ref = Schema['AssetVersionRef'];
export type Node = Rule['ast_definition']['root'];
export type Fact = Extract<Node, { node_type: 'fact_ref' }>;
export type Observation = Extract<Fact['declaration']['fact_ref'], { source: 'observation' }>;
export type Join = 'and' | 'or';

export function refKey(ref: Ref) {
  return JSON.stringify([ref.asset_id, ref.version, ref.content_hash]);
}

export function booleanFields(rule: Rule, questions: Question[]) {
  return rule.question_dependencies.flatMap(({ question_ref, required }) => {
    const question = questions.find((q) => refKey(assetRef(q)) === refKey(question_ref));
    return question?.output_fields.filter((f) => f.data_type.kind === 'boolean').map((field) => ({
      key: fieldKey(question_ref, field.field_key),
      name: field.field_key,
      node: fact(question_ref, field.field_key, required ?? true),
    })) ?? [];
  });
}

export type ConditionField = {
  key: string; name: string; node: Fact; enumValues?: string[];
};

export function conditionFields(rule: Rule, questions: Question[]): ConditionField[] {
  return rule.question_dependencies.flatMap(({ question_ref, required }) => {
    const question = questions.find((row) => refKey(assetRef(row)) === refKey(question_ref));
    return question?.output_fields.flatMap((field) => {
      const type = field.data_type;
      if (type.kind !== 'enum' && type.kind !== 'boolean') return [];
      return [{
        key: fieldKey(question_ref, field.field_key),
        name: type.kind === 'enum' ? question.name : field.field_key,
        node: fact(question_ref, field.field_key, required ?? true),
        enumValues: type.kind === 'enum' ? type.values : undefined,
      }];
    }) ?? [];
  });
}

export function fieldKey(ref: Ref, field: string) {
  return refKey(ref) + ':' + field;
}

export function fact(ref: Ref, field_key: string, required: boolean): Fact {
  return {
    node_type: 'fact_ref', node_id: '', source_path: '',
    declaration: { fact_ref: { source: 'observation', question_ref: ref, field_key },
      required, source_ast_path: '' },
  };
}

export function binary(operator: Join | 'eq', left: Node, right: Node): Node {
  return { node_type: 'binary', node_id: '', source_path: '', operator, left, right };
}

export function condition(field: ConditionField, value = field.enumValues?.[0]): Node {
  if (!field.enumValues || value === undefined) return field.node;
  return binary('eq', field.node, {
    node_type: 'literal', node_id: '', source_path: '', value,
    value_type: { kind: 'enum', values: field.enumValues },
  });
}

export function enumCondition(node: Node) {
  if (node.node_type === 'binary' && node.operator === 'eq' && node.left.node_type === 'fact_ref'
      && node.right.node_type === 'literal' && node.right.value_type.kind === 'enum' && typeof node.right.value === 'string')
    return { fact: node.left, value: node.right.value };
}

export function negate(operand: Node): Node {
  return { node_type: 'unary', node_id: '', source_path: '', operator: 'not', operand };
}

export function guarded(main: Node, test: Node): Node {
  return binary('or', main, binary('and', test, {
    node_type: 'literal', node_id: '', source_path: '', value_type: { kind: 'boolean' }, value: null,
  }));
}

export function splitGuard(node: Node): { main: Node; test?: Node } {
  if (node.node_type === 'binary' && node.operator === 'or') {
    const { left, right } = node;
    if (right.node_type === 'binary' && right.operator === 'and' &&
        right.right.node_type === 'literal' && right.right.value === null &&
        right.right.value_type.kind === 'boolean' && testFact(right.left)?.observation) {
      return { main: left, test: right.left };
    }
  }
  return { main: node };
}

export function testFact(node: Node) {
  const negative = node.node_type === 'unary' && node.operator === 'not';
  const test = negative ? node.operand : node;
  if (test.node_type !== 'fact_ref') return undefined;
  const ref = test.declaration.fact_ref;
  return { test, negative, observation: ref.source === 'observation' ? ref : undefined };
}

export function mapAst(node: Node, change: (fact: Fact) => Fact, path = '$.root'): Node {
  const location = { node_id: path, source_path: path };
  switch (node.node_type) {
    case 'fact_ref': {
      const next = change(node);
      return { ...next, ...location, declaration: { ...next.declaration, source_ast_path: path } };
    }
    case 'binary': return { ...node, ...location,
      left: mapAst(node.left, change, path + '.left'),
      right: mapAst(node.right, change, path + '.right') };
    case 'unary': return { ...node, ...location, operand: mapAst(node.operand, change, path + '.operand') };
    case 'array_literal':
      return { ...node, ...location, items: node.items.map((item, i) => {
        const source_path = path + '.items[' + i + ']';
        return { ...item, source_path, node_id: source_path };
      }) };
    default: return { ...node, ...location };
  }
}

export function replaceQuestion(rule: Rule, before: Ref, after: Ref): Rule {
  const matches = (ref: Ref) => refKey(ref) === refKey(before);
  return { ...rule,
    question_dependencies: rule.question_dependencies.map((d) =>
      matches(d.question_ref) ? { ...d, question_ref: after } : d),
    ast_definition: { ...rule.ast_definition, root: mapAst(rule.ast_definition.root, (node) => {
      const ref = node.declaration.fact_ref;
      return ref.source === 'observation' && matches(ref.question_ref)
        ? { ...node, declaration: { ...node.declaration, fact_ref: { ...ref, question_ref: after } } }
        : node;
    }) },
  };
}

export function children(node: Node): Node[] {
  switch (node.node_type) {
    case 'binary': return [node.left, node.right];
    case 'unary': return [node.operand];
    case 'array_literal': return node.items;
    default: return [];
  }
}

export function nodeLabel(node: Node) {
  switch (node.node_type) {
    case 'binary':
    case 'unary': return node.operator.toUpperCase();
    case 'literal': return node.value === null ? 'UNKNOWN' : String(node.value);
    case 'array_literal': return '数组';
    case 'fact_ref': {
      const ref = node.declaration.fact_ref;
      return ref.source === 'observation'
        ? ref.question_ref.asset_id + '.' + ref.field_key
        : ref.step_key + '.' + ref.fact_key;
    }
  }
}
