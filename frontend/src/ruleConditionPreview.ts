import { objectFields, previewText } from './previewFields';

type Condition = string | RuleConditionPreview;

type RuleConditionPreview = {
  label?: string;
  when?: string;
  allow?: string;
  region?: string;
  result?: string;
  condition?: Condition;
  exception?: Condition;
  conditions?: Condition[];
  exceptions?: Condition[];
};

function conditionText(value: unknown): string | undefined {
  return typeof value === 'string' && value.trim() ? previewText(value) : undefined;
}

function condition(value: unknown): Condition | undefined {
  return conditionText(value) ?? ruleConditionPreview(value);
}

// Candidate definitions and authored violation semantics admit open JSON on the wire.
// The business preview follows the known clause and exception shapes in those definitions.
export function ruleConditionPreview(value: unknown): RuleConditionPreview | undefined {
  const fields = objectFields(value);
  const preview: RuleConditionPreview = {};
  for (const key of Object.keys(fields)) {
    switch (key) {
      case 'label':
      case 'when':
      case 'allow':
      case 'region':
      case 'result': {
        const text = conditionText(fields[key]);
        if (text !== undefined) preview[key] = text;
        break;
      }
      case 'condition':
      case 'exception': {
        const clause = condition(fields[key]);
        if (clause !== undefined) preview[key] = clause;
        break;
      }
      case 'conditions':
      case 'exceptions': {
        const clauses = fields[key];
        if (!Array.isArray(clauses)) break;
        const known = clauses.map(condition).filter((clause) => clause !== undefined);
        if (known.length) preview[key] = known;
        break;
      }
    }
  }
  return Object.keys(preview).length ? preview : undefined;
}
