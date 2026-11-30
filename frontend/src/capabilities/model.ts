import { ScanFace, ScanText, Wrench, Workflow } from 'lucide-react';
import { assetRef } from '../api/workbench';
import type { Block, CatalogAsset, Schema } from '../api/workbench';

export type Kind = Block['asset_type'];
export const kinds = {
  question: { label: '观察问题', name: 'Question', icon: ScanText },
  subject: { label: '观察主体', name: 'Subject', icon: ScanFace },
  tool: { label: '扩展工具', name: 'Tool', icon: Wrench },
  rule: { label: '违规判定', name: 'Rule', icon: Workflow },
};
export const kindOrder: Kind[] = ['subject', 'question', 'tool'];
export function identity(asset: CatalogAsset) {
  return JSON.stringify([asset.asset_type, ...Object.values(assetRef(asset))]);
}
export function resolveAsset(items: CatalogAsset[], kind: Kind, ref: Schema['AssetVersionRef']) {
  return items.find(
    (a) =>
      a.asset_type === kind &&
      assetRef(a).asset_id === ref.asset_id &&
      a.version === ref.version &&
      a.content_hash === ref.content_hash,
  );
}
export function pretty(value: unknown) {
  return JSON.stringify(value, null, 2);
}
