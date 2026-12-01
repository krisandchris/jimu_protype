import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { Shell } from '../Shell';
import { assetRef, capabilities, inspection, ruleDrafts } from '../api/workbench';
import type { CatalogAsset } from '../api/workbench';
import snapshot from '../examples/mask.json';
import { refKey } from './ast';
import type { Rule } from './ast';

beforeEach(() => window.history.replaceState(null, '', '/'));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const records = snapshot.assets.filter((a) => ['subject', 'question', 'rule'].includes(a.asset_type)) as CatalogAsset[];
const rule = records.find((row): row is Rule => row.asset_type === 'rule')!;

function setup() {
  vi.spyOn(capabilities, 'list').mockResolvedValue(records);
  vi.spyOn(inspection, 'overview').mockResolvedValue({ rows: [], algorithm_count: 0, coverage: null, online_algorithms: null, launch_passed_algorithms: 0, unresolved_points: 0 });
  vi.spyOn(ruleDrafts, 'check').mockImplementation(async ({ rule }) => ({ rule_ref: assetRef(rule), errors: [] }));
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); };
}

const button = (name: string) => screen.getByRole('button', { name });
const crumb = (name: string) => within(screen.getByRole('navigation', { name: '面包屑' })).getByRole('button', { name });

async function openRevision() {
  setup();
  render(<Shell />);
  fireEvent.click(button('算法工作台'));
  await screen.findByText('暂无匹配待装配项');
  fireEvent.change(screen.getByLabelText('已发布规则'), { target: { value: refKey(assetRef(rule)) } });
  fireEvent.click(button('发起修订'));
  expect(button('发起的发布修订 1')).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(button('继续装配 →'));
  await screen.findByText('AST 校验通过');
  fireEvent.change(screen.getByLabelText('规则名称'), { target: { value: '编辑中' } });
  await screen.findByText('AST 校验通过');
}

test('only explicit published revisions enter the task queue and discarding before save sends no write', async () => {
  const save = vi.spyOn(ruleDrafts, 'save');
  await openRevision();
  const back = within(screen.getByRole('navigation', { name: '面包屑' })).getByRole('button', { name: '待装配清单' });
  fireEvent.click(back);
  expect(screen.getByRole('dialog', { name: '离开规则编辑？' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '继续编辑' }));
  expect(screen.getByLabelText('规则名称')).toHaveValue('编辑中');
  fireEvent.click(back);
  fireEvent.click(screen.getByRole('button', { name: '丢弃并离开' }));
  expect(screen.getByRole('button', { name: '发起的发布修订 1' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText('生命周期 · 已发布')).toBeVisible();
  expect(save).not.toHaveBeenCalled();
});


test('pending save blocks every workbench exit and submits once, then allows explicit navigation', async () => {
  await openRevision();
  let finish!: (rule: Rule) => void;
  const save = vi.spyOn(ruleDrafts, 'save').mockImplementation(() =>
    new Promise<Rule>((resolve) => { finish = resolve; }));
  fireEvent.click(button('保存新修订'));
  const pending = button('保存中…');
  expect(pending).toBeDisabled();
  expect(screen.getByText(/工作台导航已暂停/)).toBeVisible();
  fireEvent.click(pending);
  fireEvent.click(crumb('待装配清单'));
  fireEvent.click(crumb('工作台'));
  fireEvent.click(button('规则试算'));
  expect(screen.queryByRole('dialog', { name: '离开规则编辑？' })).not.toBeInTheDocument();
  expect(screen.getByLabelText('规则名称')).toHaveValue('编辑中');
  expect(save).toHaveBeenCalledTimes(1);

  const [{ draft, checked_ref }] = save.mock.calls[0];
  await act(async () => finish({ ...draft.rule, content_hash: checked_ref.content_hash }));
  expect(screen.getByText(/已保存 person_visible_no_mask@1.draft.1/)).toBeVisible();
  expect(screen.getByLabelText('规则名称')).toHaveValue('编辑中');
  fireEvent.click(crumb('待装配清单'));
  expect(screen.getByRole('heading', { name: '算法工作台 · 待装配清单' })).toBeVisible();
  expect(screen.queryByRole('dialog', { name: '离开规则编辑？' })).not.toBeInTheDocument();
});

test('a rejected save preserves the edit and restores retry and discard', async () => {
  await openRevision();
  let fail!: (error: Error) => void;
  const save = vi.spyOn(ruleDrafts, 'save').mockImplementation(() =>
    new Promise<Rule>((_, reject) => { fail = reject; }));
  fireEvent.click(button('保存新修订'));
  fireEvent.click(crumb('待装配清单'));
  await act(async () => fail(new Error('HTTP 422')));
  expect(screen.getByRole('alert')).toHaveTextContent('未能确认保存结果，修改仍保留。');
  expect(screen.getByLabelText('规则名称')).toHaveValue('编辑中');
  expect(screen.getByLabelText('规则名称')).toBeEnabled();
  expect(button('保存新修订')).toBeEnabled();
  fireEvent.click(crumb('待装配清单'));
  expect(screen.getByRole('dialog', { name: '离开规则编辑？' })).toBeVisible();
  fireEvent.click(button('丢弃并离开'));
  expect(screen.getByRole('heading', { name: '算法工作台 · 待装配清单' })).toBeVisible();
  expect(save).toHaveBeenCalledTimes(1);
});

test('creation routes carry the requirement and manual save opens the exact version', async () => {
  setup();
  const created: Rule[] = [];
  vi.mocked(capabilities.list).mockImplementation(async () => [...records, ...created]);
  vi.spyOn(ruleDrafts, 'save').mockImplementation(async ({ draft }) => {
    created.push(draft.rule);
    return draft.rule;
  });
  sessionStorage.removeItem('jimu.assembly.requirement');
  window.history.replaceState(null, '', '/algorithms');
  render(<Shell />);
  fireEvent.change(screen.getByLabelText('巡检需求'), { target: { value: '按工位观察' } });
  fireEvent.click(button('Agent 沟通 沟通需求与节点初版'));
  expect(location.pathname).toBe('/algorithms/agent');
  expect(screen.getByLabelText('巡检需求')).toHaveValue('按工位观察');
  expect(button('发送')).toBeDisabled();
  fireEvent.click(button('切换为手动创建'));
  expect(location.pathname).toBe('/algorithms/manual');
  expect(screen.getByLabelText('违规语义')).toHaveValue('按工位观察');
  const subject = records.find((item) => item.asset_type === 'subject')!;
  const question = records.find((item) => item.asset_type === 'question')!;
  await screen.findByRole('option', { name: /person_mask_observation@1/ });
  fireEvent.change(screen.getByLabelText('观察主体'), { target: { value: refKey(assetRef(subject)) } });
  fireEvent.change(screen.getByLabelText('观察问项'), { target: { value: refKey(assetRef(question)) } });
  fireEvent.change(screen.getByLabelText('触发字段'), { target: { value: 'mask_absent' } });
  fireEvent.change(screen.getByLabelText('规则名称'), { target: { value: '新规则' } });
  fireEvent.change(screen.getByLabelText('新算法标识'), { target: { value: 'new_rule' } });
  fireEvent.click(button('继续配置判定'));
  await screen.findByText('AST 校验通过');
  fireEvent.click(button('保存巡检项草稿'));
  expect(await screen.findByRole('heading', { name: '新规则' })).toBeVisible();
  expect(new URLSearchParams(location.search).get('id')).toBe('new_rule');
  expect(new URLSearchParams(location.search).get('hash')).toBe(created[0].content_hash);
  expect(vi.mocked(ruleDrafts.save)).toHaveBeenCalledTimes(1);
  sessionStorage.removeItem('jimu.assembly.requirement');
});
