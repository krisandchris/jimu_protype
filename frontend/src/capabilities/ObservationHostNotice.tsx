import type { Schema } from '../api/workbench';

export function PromptDiagnostics({ items = [] }: { items?: Schema['GuidanceDiagnostic'][] }) {
  if (!items.length) return null;
  return <div className="observation-draft-note" role="status">
    <p>以下位置需要修正后才能生成正式 N04 V2 请求。</p>
    <ul>{items.map(({ path, code }) => <li key={path}>
      <code>{path}</code> · {code === 'unmapped_member' ? '未识别的声明字段' : '观察指引格式不受支持'}
    </li>)}</ul>
  </div>;
}

export function ObservationHostNotice() {
  return <details className="observation-host-notice">
    <summary>正式 N04 · 仅发送本次目标激活的问项 · 单条 user 消息</summary>
    <p>新版宿主发送原图、标注图、宿主指令、任务索引、激活问项的指引与字段约束。平台管理标识留在编译目录和溯源记录中。</p>
    <p>激活范围取决于本次命中的规则、目标与部署锁。历史回放按记录读取原始请求。页面显示静态编排预览。</p>
  </details>;
}
