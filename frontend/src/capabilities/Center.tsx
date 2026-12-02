import { useCallback, useEffect, useMemo, useState } from 'react';
import { GitFork, ListFilter, RefreshCw, Search, Wrench } from 'lucide-react';
import { capabilities, assetRef } from '../api/workbench';
import type { CatalogAsset, Schema } from '../api/workbench';
import { LifecycleBadge, ListSearch, matchesSearch, SegmentedControl, Toast, statuses } from '../components';
import { identity, kinds, kindOrder } from './model';
import type { Kind } from './model';
import { AssetDetail } from './Detail';
import { AlgorithmGraph } from './Graph';
import { CreateQuestion } from './CreateQuestion';

import type { Crumb } from '../TopBar';
import type { OpenLink } from '../validation/evaluationLinks';
export function CapabilityCenter({ onCrumbs, initialRef, remember, open }: {
  onCrumbs: (crumbs: Crumb[]) => void;
  initialRef?: Schema['AssetVersionRef'];
  remember: (ref?: Schema['AssetVersionRef']) => void;
  open?: OpenLink;
}) {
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
        if (!active) return;
        setItems(data);
        if (initialRef) {
          const exact = data.find((asset) => {
            const ref = assetRef(asset);
            return asset.asset_type !== 'rule' && ref.asset_id === initialRef.asset_id &&
              ref.version === initialRef.version && ref.content_hash === initialRef.content_hash;
          });
          if (!exact || exact.asset_type === 'rule') {
            setError('未找到精确能力版本，请核对标识、版本与内容摘要。');
            return;
          }
          setKind(exact.asset_type);
          setSelected(identity(exact));
        }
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
  }, [load, initialRef]);
  const rules = items.filter((a) => a.asset_type === 'rule');
  const rule = rules.find((a) => identity(a) === ruleId) ?? rules[0];
  const list = items.filter(
    (a) =>
      a.asset_type === kind &&
      (!status || a.lifecycle_status === status) &&
      matchesSearch(query, a.name, assetRef(a).asset_id,
        ...(a.asset_type === 'subject' ? a.grounding_terms ?? [] : []),
        ...(a.asset_type === 'question' ? [a.observation_definition] : [])),
  );
  const questionRevisions = new Map<string, CatalogAsset[]>();
  for (const asset of items) {
    if (asset.asset_type !== 'question') continue;
    const revisions = questionRevisions.get(asset.question_id) ?? [];
    revisions.push(asset);
    questionRevisions.set(asset.question_id, revisions);
  }
  const questionRows = new Map<string, CatalogAsset>();
  for (const asset of list) {
    if (asset.asset_type !== 'question') continue;
    const row = questionRows.get(asset.question_id);
    if (!row || (row.lifecycle_status !== 'published' && asset.lifecycle_status === 'published')) {
      questionRows.set(asset.question_id, asset);
    }
  }
  const rows = kind === 'question' ? Array.from(questionRows.values()) : list;
  const current = list.find((a) => identity(a) === selected) ?? rows[0];
  const node = items.find((a) => identity(a) === inspect);
  const goGraph = useCallback(() => {
    setMode('algo');
    setInspect('');
  }, []);
  const crumbs = useMemo(
    () =>
      mode === 'block'
        ? [...(inspect ? [{ label: '算法视图', go: goGraph }] : []), { label: kinds[kind].label }]
        : node
          ? [{ label: '算法视图', go: goGraph }, { label: node.name }]
          : [{ label: '算法视图' }],
    [mode, kind, node, inspect, goGraph],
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
    remember(assetRef(a));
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
  const emptyTools =
    mode === 'block' && kind === 'tool' && !items.some((a) => a.asset_type === 'tool');
  return (
    <div className="center">
      <header className="surface center-head">
        <div className="center-heading">
          <SegmentedControl
            label="能力中心视图"
            value={mode}
            select={(v) => {
              remember();
              setMode(v);
              setInspect('');
            }}
            options={[
              { value: 'block', label: '积木视图' },
              { value: 'algo', label: '算法视图' },
            ]}
          />
        </div>
        {!loading && !error && mode === 'block' && (
          <div className="kind-row" role="group" aria-label="积木类型">
            {kindOrder.map((k) => {
              const item = kinds[k];
              return (
                <button
                  key={k}
                  data-kind={k}
                  aria-pressed={k === kind}
                  onClick={() => {
                    remember();
                    setKind(k);
                    setStatus('');
                    setQuery('');
                    setSelected('');
                    setInspect('');
                  }}
                >
                  {item.label} ({k === 'question'
                    ? new Set(items.flatMap((a) => a.asset_type === 'question' ? [a.question_id] : [])).size
                    : items.filter((a) => a.asset_type === k).length})
                </button>
              );
            })}
          </div>
        )}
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
      ) : emptyTools ? (
        <section className="surface blank tool-empty">
          <span className="kind-icon">
            <Wrench />
          </span>
          <h2>当前暂无扩展工具（0）</h2>
          <p>请由资产库维护人准备 ToolCapability 声明 JSON，导入工作台 API 配置的资产库后刷新此页。</p>
          <p><code>python -m jimu.control_plane.cli --db "$JIMU_ASSET_DB" import tool.json</code></p>
        </section>
      ) : (
        <div className="cap-columns">
          <section
            className="surface catalog-list"
            aria-label={mode === 'block' ? '资产目录' : '算法目录'}
          >
            {mode === 'block' && (
              <div className="filters">
                <ListSearch label="搜索资产" value={query} onChange={setQuery} />
                <div className="question-filter-row"><label className="status-filter">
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
                {kind === 'question' && <CreateQuestion created={(asset) => {
                  updated(asset, asset);
                  setMessage('观察问题草稿已创建');
                }} />}</div>
              </div>
            )}
            {(mode === 'block' ? rows : rules).map((row) => {
              const a = row.asset_type === 'question' && current?.asset_type === 'question' &&
                current.question_id === row.question_id ? current : row;
              return (
              <button
                className="asset-row"
                aria-pressed={
                  mode === 'block' && a.asset_type === 'question'
                    ? current?.asset_type === 'question' && a.question_id === current.question_id
                    : identity(a) === (mode === 'block' ? current && identity(current) : rule && identity(rule))
                }
                key={row.asset_type === 'question' ? row.question_id : identity(a)}
                onClick={() => {
                  if (mode === 'block') {
                    setSelected(identity(a));
                    remember(assetRef(a));
                    setInspect('');
                  } else {
                    setRuleId(identity(a));
                    setInspect('');
                  }
                }}
              >
                <span className="row-name">
                  <span>{a.name}</span>
                  {a.asset_type !== 'rule' && <LifecycleBadge status={a.lifecycle_status} />}
                </span>
                {a.asset_type === 'question' && (
                  <>
                    {a.observation_definition.trim() && <span className="question-row-summary">{a.observation_definition}</span>}
                    <small className="question-row-versions">{questionRevisions.get(a.question_id)?.length} 个版本</small>
                  </>
                )}
                <span className="row-version">
                  {a.asset_type === 'rule' && <LifecycleBadge status={a.lifecycle_status} />}
                  <code>
                    {assetRef(a).asset_id}{a.asset_type !== 'question' && '@' + a.version}
                  </code>
                </span>
              </button>
              );
            })}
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
              open={open}
              revisions={detail.asset_type === 'question'
                ? questionRevisions.get(detail.question_id)
                : undefined}
              selectRevision={(key) => {
                const revision = items.find((item) => identity(item) === key);
                if (revision) remember(assetRef(revision));
                setStatus('');
                setQuery('');
                if (mode === 'algo') setInspect(key);
                else setSelected(key);
              }}
            />
          ) : mode === 'algo' && rule ? (
            <AlgorithmGraph
              rule={rule}
              items={items}
              inspect={(a) => {
                setInspect(identity(a));
                if (a.asset_type !== 'rule') {
                  setKind(a.asset_type);
                  setSelected(identity(a));
                  setStatus('');
                  setQuery('');
                  setMode('block');
                }
              }}
            />
          ) : (
            <div className="surface blank">
              <GitFork />
              <p>选择资产后查看定义和版本引用</p>
            </div>
          )}
        </div>
      )}
      <Toast text={message} clear={clear} />
    </div>
  );
}
