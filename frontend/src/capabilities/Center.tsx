import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Blocks,
  ChevronRight,
  GitFork,
  ListFilter,
  RefreshCw,
  Search,
  Workflow,
} from 'lucide-react';
import { capabilities, assetRef } from '../api/workbench';
import type { CatalogAsset } from '../api/workbench';
import { LifecycleBadge, SegmentedControl, Toast, statuses } from '../components';
import { identity, kinds, kindOrder } from './model';
import type { Kind } from './model';
import { AssetDetail } from './Detail';
import { AlgorithmGraph } from './Graph';

export type Crumb = { label: string; go?: () => void };
export function CapabilityCenter({ onCrumbs }: { onCrumbs: (crumbs: Crumb[]) => void }) {
  const [items, setItems] = useState<CatalogAsset[]>([]);
  const [load, setLoad] = useState(0),
    [loading, setLoading] = useState(true),
    [error, setError] = useState('');
  const [mode, setMode] = useState<'block' | 'algo'>('block'),
    [kind, setKind] = useState<Kind>('question');
  const [query, setQuery] = useState(''),
    [status, setStatus] = useState('');
  const [selected, setSelected] = useState(''),
    [ruleId, setRuleId] = useState(''),
    [inspect, setInspect] = useState('');
  const [message, setMessage] = useState('');
  const clear = useCallback(() => setMessage(''), []);
  useEffect(() => {
    let active = true;
    setLoading(true);
    setError('');
    capabilities
      .list()
      .then((data) => {
        if (active) setItems(data);
      })
      .catch((e: Error) => {
        if (active) setError(e.message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [load]);
  const rules = items.filter((a) => a.asset_type === 'rule');
  const rule = rules.find((a) => identity(a) === ruleId) ?? rules[0];
  const list = items.filter(
    (a) =>
      a.asset_type === kind &&
      (!status || a.lifecycle_status === status) &&
      (a.name + ' ' + assetRef(a).asset_id).toLowerCase().includes(query.trim().toLowerCase()),
  );
  const current = list.find((a) => identity(a) === selected) ?? list[0];
  const node = items.find((a) => identity(a) === inspect);
  const goGraph = useCallback(() => setInspect(''), []);
  const crumbs = useMemo(
    () =>
      mode === 'block'
        ? [{ label: kinds[kind].label }]
        : node
          ? [{ label: '算法视图', go: goGraph }, { label: node.name }]
          : [{ label: '算法视图' }],
    [mode, kind, node, goGraph],
  );
  useEffect(() => {
    onCrumbs(crumbs);
  }, [onCrumbs, crumbs]);
  function updated(a: CatalogAsset, old: CatalogAsset) {
    const changedVersion = a.version !== old.version;
    setItems((all) => [
      ...all.filter((x) =>
        changedVersion ? identity(x) !== identity(a) : identity(x) !== identity(old),
      ),
      a,
    ]);
    if (a.asset_type !== 'rule') setKind(a.asset_type);
    setSelected(identity(a));
    setStatus('');
    setQuery('');
    if (inspect && changedVersion) {
      setMode('block');
      setInspect('');
    } else if (inspect) {
      setInspect(identity(a));
    }
  }
  const detail = mode === 'algo' ? node : current;
  return (
    <div className="center">
      <header className="center-head">
        <div className="title-block">
          <span className="header-symbol">
            <Blocks size={25} />
          </span>
          <div>
            <h1>能力中心</h1>
            <p>管理观察主体、问题与工具，查看算法的能力组成。</p>
          </div>
        </div>
        <SegmentedControl
          label="能力中心视图"
          value={mode}
          select={(v) => {
            setMode(v);
            setInspect('');
          }}
          options={[
            { value: 'block', label: '积木视图', icon: <Blocks /> },
            { value: 'algo', label: '算法视图', icon: <Workflow /> },
          ]}
        />
      </header>
      {error ? (
        <div className="blank" role="alert">
          <h2>无法读取能力目录</h2>
          <p>{error.includes('503') ? '请配置 JIMU_ASSET_DB 并启动工作台 API。' : error}</p>
          <button className="soft-btn" onClick={() => setLoad((n) => n + 1)}>
            <RefreshCw />
            重新加载
          </button>
        </div>
      ) : loading ? (
        <p role="status" className="blank">
          正在读取资产库…
        </p>
      ) : (
        <>
          {mode === 'block' && (
            <div className="kind-row" role="group" aria-label="积木类型">
              {kindOrder.map((k) => {
                const item = kinds[k];
                return (
                  <button
                    key={k}
                    data-kind={k}
                    aria-pressed={k === kind}
                    onClick={() => {
                      setKind(k);
                      setStatus('');
                      setQuery('');
                      setSelected('');
                    }}
                  >
                    <span className="kind-icon">
                      <item.icon />
                    </span>
                    <span>
                      <strong>{item.label}</strong>
                      <small>{item.name}</small>
                    </span>
                    <b>{items.filter((a) => a.asset_type === k).length}</b>
                  </button>
                );
              })}
            </div>
          )}
          <div className="cap-columns">
            <section className="surface catalog-list">
              <div className="section-title">
                <h2>{mode === 'block' ? '资产目录' : '算法目录'}</h2>
                <span className="count">{mode === 'block' ? list.length : rules.length}</span>
              </div>
              {mode === 'block' && (
                <div className="filters">
                  <label className="search">
                    <Search />
                    <input
                      aria-label="搜索资产"
                      placeholder="搜索名称或标识"
                      type="search"
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                    />
                  </label>
                  <label className="status-filter">
                    <ListFilter size={15} />
                    生命周期
                    <select
                      aria-label="生命周期筛选"
                      value={status}
                      onChange={(e) => setStatus(e.target.value)}
                    >
                      <option value="">全部状态</option>
                      {Object.entries(statuses).map(([k, v]) => (
                        <option key={k} value={k}>
                          {v}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
              )}
              {(mode === 'block' ? list : rules).map((a) => (
                <button
                  className="asset-row"
                  aria-pressed={
                    identity(a) ===
                    (mode === 'block' ? current && identity(current) : rule && identity(rule))
                  }
                  key={identity(a)}
                  onClick={() => {
                    if (mode === 'block') setSelected(identity(a));
                    else {
                      setRuleId(identity(a));
                      setInspect('');
                    }
                  }}
                >
                  <span className="row-name">
                    {a.name}
                    <ChevronRight size={15} />
                  </span>
                  <code>{assetRef(a).asset_id}</code>
                  <span className="row-meta">
                    <LifecycleBadge status={a.lifecycle_status} />
                    <small>v{a.version}</small>
                  </span>
                </button>
              ))}
              {(mode === 'block' ? !list.length : !rules.length) && (
                <div className="blank">
                  <Search />
                  <p>
                    {query || status
                      ? '没有符合条件的资产'
                      : '暂无' + (mode === 'block' ? kinds[kind].label : '算法')}
                  </p>
                  {(query || status) && (
                    <button
                      onClick={() => {
                        setQuery('');
                        setStatus('');
                      }}
                    >
                      清除筛选
                    </button>
                  )}
                </div>
              )}
            </section>
            {detail ? (
              <AssetDetail
                key={identity(detail) + detail.lifecycle_status}
                asset={detail}
                updated={updated}
                notify={setMessage}
              />
            ) : mode === 'algo' && rule ? (
              <AlgorithmGraph rule={rule} items={items} inspect={(a) => setInspect(identity(a))} />
            ) : (
              <div className="surface blank">
                <GitFork />
                <p>选择资产后查看定义和版本引用</p>
              </div>
            )}
          </div>
        </>
      )}
      <Toast text={message} clear={clear} />
    </div>
  );
}
