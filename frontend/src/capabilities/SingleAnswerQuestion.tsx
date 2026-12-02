import { useId } from 'react';
import type { Schema } from '../api/workbench';
import { EnumValueChips } from './EnumValueChips';

export type SingleAnswer = Schema['ObservationQuestionV1'];

export function readSingleAnswer(question?: Schema['QuestionDefinition-Output'] | null): SingleAnswer | null {
  const value = question?.structured_prompt.n04_single_answer_v1;
  if (!value || typeof value !== 'object' || !('target' in value) || !('output' in value)) return null;
  const { target, output } = value;
  return typeof target === 'string' && Array.isArray(output) && output.every((label) => typeof label === 'string')
    ? { target, output } : null;
}

export function singleAnswerError({ target, output }: SingleAnswer) {
  if (!/[\p{L}\p{N}]/u.test(target)) return '请输入视觉目标。';
  if (target !== target.trim() || Array.from(target).length > 80 ||
    /[^\S ]|[\p{Cc}\p{Cf}\p{Cs}]|:\/\/|违规|处罚|最终判定|业务裁决|忽略.{0,6}指令|\b(?:violation|verdict|penalty|noncompliant|ignore previous)\b/iu.test(target)) {
    return '视觉目标须为一行、最多 80 字，只描述可见事实。';
  }
  if (!output.some((label) => label !== 'unknown')) return '请至少添加一个可观察答案。';
  return '';
}

export function SingleAnswerEditor({ value, change }: {
  value: SingleAnswer;
  change: (value: SingleAnswer) => void;
}) {
  const help = useId();
  return <div className="observation-card">
    <label className="edit-label">视觉目标
      <input name="target" required value={value.target} aria-describedby={help}
        onChange={(event) => change({ ...value, target: event.target.value })} />
    </label>
    <p id={help}>一行，最多 80 字。只描述画面中可观察的事实。</p>
    <fieldset>
      <legend>作者声明的答案枚举</legend>
      <EnumValueChips values={value.output} strict change={(output) => change({ ...value, output })} />
      <UnknownHelp />
    </fieldset>
  </div>;
}

export function UnknownHelp() {
  return <p>作者枚举按声明顺序保留，重复标签会被拒绝。小写 <code>unknown</code> 表示无法判断，显式填写时保留原位，省略时系统在末尾补入一次。</p>;
}
