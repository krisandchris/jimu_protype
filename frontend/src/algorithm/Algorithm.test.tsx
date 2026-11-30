import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { Shell } from '../Shell';
import { assetRef, capabilities, ruleDrafts } from '../api/workbench';
import type { CatalogAsset } from '../api/workbench';
import snapshot from '../examples/mask.json';
import { refKey } from './ast';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

test('only explicit published revisions enter the task queue and the source filter survives leaving an edit', async () => {
  const records = snapshot.assets.filter((a) => ['subject', 'question', 'rule'].includes(a.asset_type)) as CatalogAsset[];
  const rule = records.find((r) => r.asset_type === 'rule')!;
  vi.spyOn(capabilities, 'list').mockResolvedValue(records);
  vi.spyOn(ruleDrafts, 'check').mockImplementation(async ({ rule }) => ({ rule_ref: assetRef(rule), errors: [] }));
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); };

  render(<Shell />);
  fireEvent.click(screen.getByRole('button', { name: '算法工作台' }));
  await screen.findByText('暂无匹配待装配项');
  fireEvent.change(screen.getByLabelText('已发布规则'), { target: { value: refKey(assetRef(rule)) } });
  fireEvent.click(screen.getByRole('button', { name: '发起修订' }));
  expect(screen.getByRole('button', { name: '发起的发布修订 1' })).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: '继续装配 →' }));
  await screen.findByText('AST 校验通过');
  fireEvent.change(screen.getByLabelText('规则名称'), { target: { value: '编辑中' } });
  await screen.findByText('AST 校验通过');
  const back = within(screen.getByRole('navigation', { name: '面包屑' })).getByRole('button', { name: '待装配清单' });
  fireEvent.click(back);
  expect(screen.getByRole('dialog', { name: '离开规则编辑？' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '继续编辑' }));
  expect(screen.getByLabelText('规则名称')).toHaveValue('编辑中');
  fireEvent.click(back);
  fireEvent.click(screen.getByRole('button', { name: '丢弃并离开' }));
  expect(screen.getByRole('button', { name: '发起的发布修订 1' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText('生命周期 · 已发布')).toBeVisible();
});
