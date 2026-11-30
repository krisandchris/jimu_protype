import { api } from './client';
import type { components } from './schema';

export type Schema = components['schemas'];

async function receive<T>(
  request: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const reply = await request;
  if (reply.data !== undefined) return reply.data;
  throw new Error(`HTTP ${reply.response.status}\n${JSON.stringify(reply.error, null, 2)}`);
}

export const workbench = {
  gate: (snapshot_json: string) =>
    receive(api.POST('/api/v1/releases/gate', { body: { snapshot_json } })),
  hash: (asset_json: string) => receive(api.POST('/api/v1/assets/hash', { body: { asset_json } })),
  trials: (body: Schema['Trial']) => receive(api.POST('/api/v1/rules/trials', { body })),
  evaluate: (body: Schema['FactTrial']) => receive(api.POST('/api/v1/rules/evaluate', { body })),
  compile: (body: Schema['Build']) => receive(api.POST('/api/v1/bundles/compile', { body })),
  bind: (body: Schema['Bind']) => receive(api.POST('/api/v1/deployments/bind', { body })),
  disposition: (body: Schema['DispatchPolicy']) =>
    receive(api.POST('/api/v1/deployments/disposition', { body })),
  diff: (body: Schema['Compare']) => receive(api.POST('/api/v1/assets/diff', { body })),
  checkSwitch: (body: Schema['RevisionSwitch']) =>
    receive(api.POST('/api/v1/assets/check-switch', { body })),
};
