import { useEffect, useState } from 'react';
import { evaluations } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { AssetVersionRefChip, ListSearch, matchesSearch } from '../components';
import { Table } from '../inspection/common';
import { refKey } from '../algorithm/ast';
import { EvaluationLink, evaluationTarget, selectionKey } from './evaluationLinks';
import type { EvalLink, OpenLink } from './evaluationLinks';

export function EvaluationDatasets({ link, open, query, setQuery }: {
  link?: EvalLink; open: OpenLink; query: string; setQuery: (value: string) => void;
}) {
  const [catalog, setCatalog] = useState<Schema['EvaluationDatasetCatalog']>();
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    void evaluations.datasets().then((entries) => { if (active) setCatalog(entries); })
      .catch((reason: unknown) => { if (active) setError(String(reason)); });
    return () => { active = false; };
  }, []);

  const rows = catalog?.datasets;
  const selected = link?.dataset && rows?.find(({ dataset }) => refKey(dataset.ref) === refKey(link.dataset!));
  const shown = rows?.filter(({ dataset, catalog_source, usages }) => matchesSearch(query, dataset.name,
    dataset.ref.asset_id, dataset.ref.version, dataset.source, dataset.scope, catalog_source ?? '',
    ...usages.map((entry) => entry.evidence_source)));
  return <div className="validation-stack evaluation-datasets">
    <section className="panel validation-pad">
      <div className="validation-row">
        <div><h2>测试数据集清单</h2><p className="validation-muted">只读目录 · 安装方登记的数据集和证据来源</p></div>
        <ListSearch label="搜索测试数据集" value={query} onChange={setQuery} />
      </div>
      {!rows && !error && <p role="status">正在读取测试数据目录…</p>}
      {error && <p role="alert" className="validation-error">{error}</p>}
      {catalog && <ul className="validation-inline validation-muted" aria-label="评测来源状态" aria-live="polite">
        {catalog.sources.map(({ kind, status, source, code }) => <li key={kind}>
          <span className={'validation-tag ' + (status === 'unavailable' ? 'failed' : '')}>
            {{ catalog: '数据集登记', rule: '算法证据', question: 'N04 证据' }[kind]} ·
            {{ available: ' 可用', unconfigured: ' 未配置', unavailable: ' 不可用' }[status]}
          </span>
          {source && <> {source}</>}{code && <> · <code>{code}</code></>}
        </li>)}
      </ul>}
      {shown && !shown.length && <p role="status">{rows?.length ? '没有符合条件的数据集。' : '暂无已登记的数据集或样本证据。'}</p>}
      {shown && shown.length > 0 && <Table name="已登记测试数据集" headings={['数据集／精确版本', '登记来源', '使用范围', '操作']}>
        {shown.map(({ dataset, catalog_source, usages }) => <tr key={refKey(dataset.ref)}>
          <th scope="row">{dataset.name}<small><AssetVersionRefChip value={dataset.ref} kind="dataset" /></small></th>
          <td>{catalog_source ?? '离线证据登记'}<small>{dataset.source}</small></td>
          <td>{dataset.scope}<small>{usages.length ? `${usages.length} 项受评版本与字段` : '暂无已登记样本'}</small></td>
          <td><EvaluationLink target={evaluationTarget('datasets', { dataset: dataset.ref })} open={open}
            current={selected?.dataset.ref === dataset.ref}>查看来源</EvaluationLink></td>
        </tr>)}
      </Table>}
    </section>
    {rows && link?.dataset && !selected && <section className="panel validation-pad">
      <h2>当前目录未登记此精确数据集版本</h2>
      <AssetVersionRefChip value={link.dataset} kind="dataset" />
      <p className="validation-muted">历史报告保留当时的数据集锁与证据来源，可返回报告核对。</p>
    </section>}
    {selected && <section className="panel validation-pad">
      <div className="validation-inline"><h2>{selected.dataset.name} · 样本来源</h2>
        <AssetVersionRefChip value={selected.dataset.ref} kind="dataset" /></div>
      <p className="validation-muted">来源 · {selected.dataset.source}</p>
      {!selected.usages.length && <p role="status">此版本已登记目录，尚无可用于重算的样本证据。</p>}
      {selected.usages.length > 0 && <Table name="样本来源及评测入口" headings={['受评版本', '样本数', '标签与观测来源', '操作']}>
        {selected.usages.map(({ selection, target_name, sample_count, evidence_source }) => {
          const detail = { ref: selection.target_ref, dataset: selection.dataset_ref,
            kind: selection.kind, field: selection.field_key ?? undefined };
          return <tr key={JSON.stringify([selection.kind, selectionKey(selection)])}>
            <th scope="row">{target_name}{selection.field_key && ` · ${selection.field_key}`}
              <small><AssetVersionRefChip value={selection.target_ref} kind={selection.kind} /></small></th>
            <td>{sample_count}</td><td>{evidence_source}</td>
            <td><div className="validation-inline">
              <EvaluationLink target={evaluationTarget(selection.kind, detail)} open={open}>查看结果</EvaluationLink>
              <EvaluationLink target={evaluationTarget('launch', detail)} open={open}>去发起评测</EvaluationLink>
            </div></td>
          </tr>;
        })}
      </Table>}
    </section>}
  </div>;
}
