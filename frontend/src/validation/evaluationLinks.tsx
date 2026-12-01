import type { MouseEvent, ReactNode } from 'react';
import type { Schema } from '../api/workbench';
import type { EvaluationPage, WorkbenchLink } from '../inspection/common';
import { workbenchHref } from '../workbenchRoutes';
import { refKey } from '../algorithm/ast';

export type EvalLink = Extract<WorkbenchLink, { page: '评测中心' }>;
export type OpenLink = (target: WorkbenchLink, event?: MouseEvent<HTMLAnchorElement>) => void;
export const metricNames = { precision: '精确率', recall: '召回率', unknown_rate: '无法判断率', f1: '综合 F1' } as const;
export const operatorLabels = { gte: '≥', lte: '≤' } as const;
export const unsupported = {
  subject: 'N03 评测结果协议尚未接入。定位评测需要匹配规则、标注真值和集合定义。',
  tool: 'N05 评测结果协议尚未接入。工具评测需要输入样本、数值容差和错误期望。',
} as const;

export function evaluationSourceError(kind: 'rule' | 'question', reason: unknown) {
  return (kind === 'rule' ? '算法登记证据' : 'N04 登记证据') + '无法读取。' + String(reason);
}

export const evaluationTarget = (view: EvaluationPage, details: Omit<EvalLink, 'page' | 'view'> = {}): EvalLink =>
  ({ page: '评测中心', view, ...details });

export function selectionKey({ target_ref, dataset_ref, field_key }: Schema['EvaluationSelection']) {
  return JSON.stringify([refKey(target_ref), refKey(dataset_ref), field_key ?? null]);
}

export function matchesLink(selection: Schema['EvaluationSelection'], link?: EvalLink) {
  return (!link?.ref || refKey(link.ref) === refKey(selection.target_ref))
    && (!link?.dataset || refKey(link.dataset) === refKey(selection.dataset_ref))
    && (!link?.field || link.field === selection.field_key);
}

export function EvaluationLink({ target, open, children, className = 'evaluation-link', current }: {
  target: WorkbenchLink; open: OpenLink; children: ReactNode; className?: string; current?: boolean;
}) {
  return <a className={className} href={workbenchHref(target.page, target)}
    aria-current={current || undefined} onClick={(event) => open(target, event)}>{children}</a>;
}
