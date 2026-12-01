import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { Shell } from './Shell';
import { assetRef, capabilities, inspection, scenes } from './api/workbench';
import type { CatalogAsset, Schema } from './api/workbench';
import snapshot from './examples/mask.json';
import { workbenchHref } from './workbenchRoutes';

const declaration = snapshot as Schema['DeclarativeSnapshot'];
const rule = (snapshot.assets as CatalogAsset[]).find((asset) => asset.asset_type === 'rule')!;
const ruleRef = assetRef(rule);
const release = declaration.release;
const sceneRef = { asset_id: release.scenario_id, version: release.version, content_hash: release.content_hash };
const sceneHref = workbenchHref('场景与发布', { page: '场景与发布', ref: sceneRef });
const coverage = { projects: 0, points: 0 };
const empty: Schema['InspectionOverview'] = {
  rows: [], algorithm_count: 0, coverage: null, online_algorithms: null, launch_passed_algorithms: 0, unresolved_points: 0,
};
const overview: Schema['InspectionOverview'] = {
  ...empty,
  algorithm_count: 1,
  rows: [{
    coverage, history: [],
    selected: {
      coverage, releases: [], scopes: [], current_gate: { status: 'missing', rule_ref: ruleRef },
      lifecycle: 'published', name: rule.name, rule_ref: ruleRef, status: 'pending_evaluation',
    },
  }],
};

beforeEach(() => {
  history.pushState(null, '', '/');
  vi.spyOn(capabilities, 'list').mockResolvedValue([rule]);
  vi.spyOn(scenes, 'list').mockResolvedValue([{ ref: sceneRef, release }]);
  vi.spyOn(scenes, 'drafts').mockResolvedValue([]);
  vi.spyOn(scenes, 'read').mockResolvedValue({
    ref: sceneRef, snapshot: declaration, snapshot_json: JSON.stringify(declaration), bundles: [], observation_previews: [],
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const button = (name: string) => screen.getByRole('button', { name });
const overviewSearch = () => screen.findByRole('searchbox', { name: '搜索巡检算法' });
const sceneSearch = () => screen.findByRole('searchbox', { name: '搜索场景' });
const region = () => screen.getByRole('region', { name: '巡检项全景清单' });

test.each([true, false])('overview focus returns to its trigger or the search after detail reload (row remains: %s)', async (rowRemains) => {
  vi.spyOn(inspection, 'overview').mockResolvedValueOnce(overview).mockResolvedValue(rowRemains ? overview : empty);
  render(<Shell />);
  fireEvent.change(await overviewSearch(), { target: { value: ruleRef.asset_id } });
  fireEvent.click(button('待上线'));
  region().scrollTop = 183;
  fireEvent.scroll(region());
  const trigger = region().querySelector<HTMLAnchorElement>('.overview-actions a')!;
  fireEvent.click(trigger);
  expect(screen.getByRole('heading', { name: `${ruleRef.asset_id}@${ruleRef.version}` })).toHaveFocus();
  await screen.findByRole('heading', { name: rule.name });

  cleanup();
  render(<Shell />);
  await screen.findByRole('button', { name: '以此版本创建修订' });
  fireEvent.click(button('返回巡检项总览'));
  const search = await overviewSearch();
  expect(search).toHaveValue(ruleRef.asset_id);
  expect(button('待上线')).toHaveAttribute('aria-pressed', 'true');
  const target = rowRemains ? region().querySelector<HTMLAnchorElement>('.overview-actions a')! : search;
  expect(target).toHaveFocus();
  expect(region().scrollTop).toBe(183);
});

test('scene link pushes one exact entry and its list search survives both reloads', async () => {
  history.replaceState(null, '', '/scenes');
  const length = history.length;
  render(<Shell />);
  fireEvent.change(await sceneSearch(), { target: { value: sceneRef.asset_id } });
  fireEvent.click(await screen.findByRole('button', { name: '进入场景' }));
  await screen.findByRole('button', { name: '提交编译出包' });
  expect(window.location.pathname + window.location.search).toBe(sceneHref);
  expect(history.length).toBe(length + 1);
  expect(scenes.read).toHaveBeenCalledTimes(1);
  expect(scenes.read).toHaveBeenLastCalledWith(sceneRef);

  cleanup();
  render(<Shell />);
  await screen.findByRole('button', { name: '提交编译出包' });
  fireEvent.click(button('返回场景列表'));
  expect(await sceneSearch()).toHaveValue(sceneRef.asset_id);
  expect(location.search).toBe('');
  expect(screen.queryByRole('button', { name: '返回场景列表' })).toBeNull();
  expect(history.length).toBe(length + 1);
  cleanup();
  render(<Shell />);
  expect(await sceneSearch()).toHaveValue(sceneRef.asset_id);
  history.forward();
  await screen.findByRole('button', { name: '提交编译出包' });
  expect(location.pathname + location.search).toBe(sceneHref);
});

test('a directly opened scene returns to the list without a new history entry', async () => {
  history.replaceState(null, '', sceneHref);
  const length = history.length;
  render(<Shell />);
  await screen.findByRole('button', { name: '提交编译出包' });
  fireEvent.click(button('返回场景列表'));
  await sceneSearch();
  await waitFor(() => expect(location.pathname + location.search).toBe('/scenes'));
  expect(history.length).toBe(length);
  expect(screen.queryByRole('button', { name: '返回场景列表' })).toBeNull();
});
