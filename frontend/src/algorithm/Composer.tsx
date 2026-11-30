import { useState } from 'react';
import { Send } from 'lucide-react';

const layers = ['判定目标', '看谁（观察主体）', '问什么（观察问题）', '怎么判定（三值逻辑表达）'] as const;

type Blueprint = Record<(typeof layers)[number], string>;
export interface AssemblyAdapter {
  generate(request: { requirement: string; conversation: string[] }): Promise<{
    reply: string;
    blueprint: Blueprint;
  }>;
}

export function Composer({ adapter }: { adapter?: AssemblyAdapter }) {
  const [requirement, setRequirement] = useState('');
  const [conversation, setConversation] = useState<string[]>([]);
  const [blueprint, setBlueprint] = useState<Blueprint>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function send() {
    if (!adapter || busy || !requirement.trim()) return;
    setBusy(true);
    setError('');
    try {
      const result = await adapter.generate({ requirement: requirement.trim(), conversation });
      setConversation([...conversation, requirement.trim(), result.reply]);
      setBlueprint(result.blueprint);
      setRequirement('');
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  return <div className="algorithm composer">
    <header className="panel algorithm-heading">
      <div><h1>智能装配 · 判定蓝图</h1><p>{adapter ? '装配服务已接入' : '装配服务未接入'}</p></div>
      <button className="action" disabled={busy} onClick={() => {
        setRequirement(''); setConversation([]); setBlueprint(undefined); setError('');
      }}>清空重做</button>
    </header>
    <div className="composer-split">
      <section className="panel composer-panel">
        <header><h2>需求转译对话</h2></header>
        <div className="composer-dialog" aria-live="polite">
          {conversation.length ? conversation.map((message, i) =>
            <p key={i} className={i % 2 ? 'assistant-message' : 'own-message'}>{message}</p>)
            : <p>{adapter ? '输入一句话描述要巡检的场景。' : '接入装配服务后，可以提交巡检需求并接收判定蓝图。'}</p>}
          {error && <p role="alert">{error}</p>}
        </div>
        <form onSubmit={(e) => { e.preventDefault(); void send(); }}>
          <input aria-label="巡检需求" value={requirement} onChange={(e) => setRequirement(e.target.value)}
            placeholder="例如：人员未佩戴口罩" disabled={busy} />
          <button className="primary-btn" disabled={!adapter || busy || !requirement.trim()}>
            <Send size={14} /> 发送
          </button>
        </form>
      </section>
      <section className="panel composer-panel">
        <header><h2>实时判定蓝图画布</h2><span>四层结构</span></header>
        <div className="dot-grid">
          <ol className="blueprint">
            {layers.map((layer) => <li key={layer}>
              <div className="blueprint-step"><h3>{layer}</h3><p>{blueprint?.[layer] ?? '等待装配服务'}</p></div>
            </li>)}
          </ol>
        </div>
      </section>
    </div>
  </div>;
}
