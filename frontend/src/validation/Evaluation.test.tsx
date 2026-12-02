import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { evaluations } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { EvaluationLaunch } from './EvaluationLaunch';
import { Evaluation } from './Evaluation';
import { evaluationTarget } from './evaluationLinks';
import { readWorkbenchLocation, workbenchHref } from '../workbenchRoutes';

const exact = { asset_id: 'rule', version: 'old-1', content_hash: 'sha256:rule' };
const dataset = { asset_id: 'dataset', version: 'old-2', content_hash: 'sha256:dataset' };
const reportRef = { asset_id: 'report', version: '1', content_hash: 'sha256:report' };
const selection = { kind: 'rule', target_ref: exact, dataset_ref: dataset } as const;
const sample: Schema['EvaluationInput'] = {
  report: {
    selection,
    target_name: '历史算法',
    dataset: { ref: dataset, name: '测试数据', source: '标注登记', scope: '离线真值' },
    status: 'failed', precision: 0, recall: 0, unknown_rate: 0, f1: 0,
    minimum_precision: 1, minimum_recall: 1,
    sample_count: 2, truth_known_count: 2, evidence_digest: 'sha256:evidence',
    cases: [], confusion: [],
  },
  evidence_source: 'observed-labels.json',
};
const saved: Schema['StoredEvaluation'] = {
  ref: reportRef,
  snapshot: {
    report_id: 'report', evaluated_at: '2026-12-01T00:00:00Z', gate_status: 'passed',
    policy_version: 'registered-binary-gate/1',
    report: sample.report, evidence_source: sample.evidence_source, metrics: [],
    original_run: { rule_ref: exact, dataset_ref: dataset, minimum_precision: 1, minimum_recall: 1, samples: [] },
  },
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

test('blocks empty and all-disabled metrics, saves an enabled zero threshold once', async () => {
  vi.spyOn(evaluations, 'inputs').mockResolvedValue([sample]);
  vi.spyOn(evaluations, 'replays').mockResolvedValue([]);
  const rescore = vi.spyOn(evaluations, 'rescore').mockResolvedValue(saved);
  const user = userEvent.setup();
  const open = vi.fn();
  render(<EvaluationLaunch link={evaluationTarget('launch', { kind: 'rule', ref: exact, dataset })} open={open} />);
  const button = screen.getByRole('button', { name: '重算已登记证据' });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
  expect(screen.getByRole('alert')).toHaveTextContent('请至少启用一项适用指标');
  expect(rescore).not.toHaveBeenCalled();

  await user.click(screen.getByRole('button', { name: '添加指标' }));
  await user.type(screen.getByRole('spinbutton', { name: '阈值' }), '0');
  await user.click(screen.getByRole('checkbox', { name: '启用精确率' }));
  await user.click(button);
  expect(screen.getByRole('alert')).toHaveTextContent('请至少启用一项适用指标');
  expect(rescore).not.toHaveBeenCalled();

  await user.click(screen.getByRole('checkbox', { name: '启用精确率' }));
  await user.click(button);
  expect(rescore).toHaveBeenCalledExactlyOnceWith({
    selection, metrics: [{ metric: 'precision', operator: 'gte', enabled: true, threshold: 0 }],
  });
  expect(open).toHaveBeenCalledWith(evaluationTarget('rule', { ref: exact, dataset, report: reportRef, kind: 'rule' }));
});

test('shows protocol gaps and never sends a rescore for unsupported types', async () => {
  const inputs = vi.spyOn(evaluations, 'inputs').mockResolvedValue([]);
  vi.spyOn(evaluations, 'replays').mockResolvedValue([]);
  const rescore = vi.spyOn(evaluations, 'rescore');
  const user = userEvent.setup();
  render(<EvaluationLaunch open={vi.fn()} />);
  await screen.findByText('当前没有已登记的标签与观测。');
  await user.click(screen.getByRole('button', { name: '观察主体 N03' }));
  expect(screen.getByRole('status')).toHaveTextContent('N03 评测结果协议尚未接入');
  await user.click(screen.getByRole('button', { name: '扩展工具 N05' }));
  expect(screen.getByRole('status')).toHaveTextContent('N05 评测结果协议尚未接入');
  expect(screen.queryByRole('button', { name: '重算已登记证据' })).toBeNull();
  expect(inputs).toHaveBeenCalledExactlyOnceWith('rule');
  expect(rescore).not.toHaveBeenCalled();
});

test('preserves exact result, target and dataset locks in deep links', () => {
  const target = evaluationTarget('question', { kind: 'question', ref: exact, dataset, report: reportRef, field: 'bool_x' });
  const url = new URL(workbenchHref(target.page, target), window.location.origin);
  expect(readWorkbenchLocation(url as unknown as Location)).toEqual({ page: target.page, link: target });
});

test('displays an unavailable stored report without hiding or selecting healthy reports', async () => {
  vi.spyOn(evaluations, 'inputs').mockResolvedValue([]);
  const damaged = { ...reportRef, asset_id: 'broken-report', content_hash: 'sha256:broken' };
  vi.spyOn(evaluations, 'reports').mockResolvedValue([
    { ref: damaged, status: 'corrupt', code: 'evaluation_report_corrupt' },
    saved,
  ]);
  const open = vi.fn();
  render(<Evaluation onCrumbs={vi.fn()} open={open} searches={{}} setSearch={vi.fn()} />);
  const warning = await screen.findByText('已存评测报告损坏，需核对报告存储');
  await userEvent.click(warning);
  expect(open).not.toHaveBeenCalled();
  expect(screen.getByText('broken-report@1 · sha256:broken')).toBeVisible();
  await userEvent.click(screen.getByRole('link', { name: /历史算法/ }));
  expect(open.mock.calls[0][0]).toMatchObject({ report: reportRef, ref: exact, dataset });
});
