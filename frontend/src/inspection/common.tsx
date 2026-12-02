import { useId, useRef } from 'react';
import type { ReactNode, Ref, UIEventHandler } from 'react';
import { Route, X } from 'lucide-react';
import type { Schema } from '../api/workbench';

export type ExactRef = Schema['AssetVersionRef'];
export type EvaluationPage = 'rule' | 'question' | 'launch' | 'datasets';
export type EvaluationBlock = 'question' | 'subject' | 'tool';
export type WorkbenchLink =
  | { page: '算法工作台'; ref?: ExactRef; create?: boolean; assembly?: 'agent' | 'manual';
      subject?: ExactRef; question?: ExactRef }
  | { page: '能力中心'; ref: ExactRef }
  | { page: '评测中心'; view?: EvaluationPage; ref?: ExactRef; dataset?: ExactRef; report?: ExactRef;
      kind?: 'rule' | EvaluationBlock; field?: string }
  | { page: '场景与发布'; ref?: ExactRef; bundle?: string; create?: boolean; report?: ExactRef }
  | { page: '部署与策略'; ref?: ExactRef; bundle?: string; point?: Pick<Schema['PointRecord'], 'deployment_digest' | 'policy_digest' | 'project' | 'point'>; rule?: ExactRef };

export function Table({ name, headings, children, containerRef, onScroll }: {
  name: string; headings: string[]; children: ReactNode;
  containerRef?: Ref<HTMLDivElement>; onScroll?: UIEventHandler<HTMLDivElement>;
}) {
  return <div className="inspection-table" role="region" tabIndex={0} aria-label={name} ref={containerRef} onScroll={onScroll}>
    <table><thead><tr>{headings.map((heading) => <th scope="col" key={heading}>{heading}</th>)}</tr></thead>
      <tbody>{children}</tbody>
    </table>
  </div>;
}

export function Diagnostic({ value }: { value: unknown }) {
  return <details className="inspection-diagnostic"><summary>查看完整回执</summary>
    <pre>{JSON.stringify(value, null, 2)}</pre></details>;
}

const stages = [
  ['N01 · 图像接入', '锁定单次执行与部署身份，检查图像质量并决定是否进入图执行。'],
  ['N02 · 联合触发', '按绑定能力识别主体或规则候选。没有命中规则时结束为 Clean Frame。'],
  ['N03 · 联合定位', '定位对象或对象组并规划有效的规则评估。零有效评估同样走 Clean Frame。'],
  ['N04 · 联合观察', '生成最终观察事实。N03 完成后与 N05 并行；观察重试不重复调用 N05。'],
  ['N05 · 工具事实', '执行点位对应 Bundle 锁定的工具计划，保留目标级与全图工具事实。'],
  ['N06 · 类别判断', '等待 N04 最终 Attempt 与 N05 最终执行。冻结 D05 的 JEV 排名与规则 AST 独立判断，再逐目标比较。宿主另有按绑定协议输出逐对象匹配的路径。'],
];

export function PipelineHelp() {
  const title = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  return <>
    <button type="button" className="soft-btn" onClick={() => dialog.current?.showModal()}>
      <Route size={15} />N01→N06 链路说明
    </button>
    <dialog className="ref-dialog inspection-dialog" ref={dialog} aria-labelledby={title}>
      <div className="dialog-head"><Route size={18} /><h2 id={title}>N01→N06 运行链路</h2>
        <form method="dialog"><button autoFocus aria-label="关闭链路说明"><X size={18} /></button></form>
      </div>
      <ol>{stages.map(([label, text]) => <li key={label}><strong>{label}</strong><p>{text}</p></li>)}</ol>
    </dialog>
  </>;
}
