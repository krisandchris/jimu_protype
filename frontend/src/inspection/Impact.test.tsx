import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { inspection } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { refKey } from '../algorithm/ast';
import { Impact } from './Impact';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const version = (number: string) => ({ asset_id: 'exact-question', version: number, content_hash: `sha256:${number.repeat(64)}` });
const a = version('1');
const b = version('2');
const c = version('3');
const label = (name: string) => screen.getByRole('combobox', { name });
const button = (name: string) => screen.getByRole('button', { name });
function response(before: typeof a, after: typeof a): Schema['InspectionDiff'] {
  return {
    asset_type: 'question',
    diff: { before, after, downstream: { references: [], releases: [] }, changes: [], prompt_diff: [], broken_paths: [], switch_blocked: false },
    points: [], registry_status: 'available', settings_status: 'available', rule_paths: [],
    fields: [{ field_key: `new_field_v${after.version}`, change: 'added', before: null, after: null }],
  };
}

test('empty selection sends no compare and a late older request cannot replace the exact new pair', async () => {
  vi.spyOn(inspection, 'versions').mockResolvedValue([a, b, c].map((ref) => ({ ref, name: '测试问项', asset_type: 'question' })));
  let resolveOld!: (row: Schema['InspectionDiff']) => void;
  const old = new Promise<Schema['InspectionDiff']>((resolve) => { resolveOld = resolve; });
  const impact = vi.spyOn(inspection, 'impact').mockReturnValueOnce(old).mockResolvedValueOnce(response(a, c));
  render(<Impact open={vi.fn()} onContext={vi.fn()} />);
  await screen.findByRole('option', { name: '测试问项 · exact-question' });
  expect(label('对比对象')).toHaveValue('');
  expect(label('基准版本')).toHaveValue('');
  expect(label('目标版本')).toHaveValue('');
  expect(impact).not.toHaveBeenCalled();
  fireEvent.change(label('对比对象'), { target: { value: a.asset_id } });
  fireEvent.change(label('基准版本'), { target: { value: refKey(a) } });
  expect(impact).not.toHaveBeenCalled();
  fireEvent.change(label('目标版本'), { target: { value: refKey(b) } });
  await waitFor(() => expect(impact).toHaveBeenCalledTimes(1));
  fireEvent.change(label('目标版本'), { target: { value: refKey(c) } });
  expect(await screen.findByText('new_field_v3')).toBeVisible();
  expect(impact.mock.calls[0][1].aborted).toBe(true);
  await act(async () => resolveOld(response(a, b)));
  expect(screen.getByText('new_field_v3')).toBeVisible();
  expect(screen.queryByText('new_field_v2')).not.toBeInTheDocument();
  fireEvent.click(button('观察主体 · N03'));
  expect(label('对比对象')).toHaveValue('');
  expect(label('基准版本')).toHaveValue('');
  expect(label('目标版本')).toHaveValue('');
  expect(impact).toHaveBeenCalledTimes(2);
});

test('returning refreshes the directory without repeating the settled comparison', async () => {
  const directory = (...refs: typeof a[]) => refs.map((ref) => ({ ref, name: '问项', asset_type: 'question' as const }));
  let resolveOld!: (rows: ReturnType<typeof directory>) => void;
  const old = new Promise<ReturnType<typeof directory>>((resolve) => { resolveOld = resolve; });
  const versions = vi.spyOn(inspection, 'versions')
    .mockResolvedValueOnce(directory(a, b)).mockReturnValueOnce(old).mockResolvedValueOnce(directory(a, b, c));
  const impact = vi.spyOn(inspection, 'impact').mockResolvedValue(response(a, b));
  const props = { open: vi.fn(), onContext: vi.fn() };
  const { rerender } = render(<Impact {...props} />);
  await screen.findByRole('option', { name: '问项 · exact-question' });
  fireEvent.change(label('对比对象'), { target: { value: a.asset_id } });
  fireEvent.change(label('基准版本'), { target: { value: refKey(a) } });
  fireEvent.change(label('目标版本'), { target: { value: refKey(b) } });
  await screen.findByText('new_field_v2');
  rerender(<Impact active={false} {...props} />);
  rerender(<Impact active {...props} />);
  await waitFor(() => expect(versions).toHaveBeenCalledTimes(2));
  rerender(<Impact active={false} {...props} />);
  rerender(<Impact active {...props} />);
  await waitFor(() => expect(versions).toHaveBeenCalledTimes(3));
  await waitFor(() => expect(label('目标版本').querySelector('option[value*="333333"]')).toBeInTheDocument());
  await act(async () => resolveOld(directory(a)));
  expect(versions.mock.calls[1][0]?.aborted).toBe(true);
  expect(label('目标版本')).toHaveValue(refKey(b));
  expect(label('目标版本').querySelector('option[value*="333333"]')).toBeInTheDocument();
  expect(impact).toHaveBeenCalledTimes(1);
});
