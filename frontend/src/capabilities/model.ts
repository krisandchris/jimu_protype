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
export const kindOrder: Kind[] = ['question', 'subject', 'tool'];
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

export function fieldRules({ required, nullable = false, unknown_allowed = true }: {
  required?: unknown;
  nullable?: unknown;
  unknown_allowed?: unknown;
}) {
  return [
    required === true ? '必填' : required === false ? '选填' : '必填规则待校验',
    nullable === true ? '可空' : nullable === false ? '不可空' : '空值规则待校验',
    unknown_allowed === true ? '允许 unknown' : unknown_allowed === false ? '禁止 unknown' : 'unknown 规则待校验',
  ].join(' · ');
}
