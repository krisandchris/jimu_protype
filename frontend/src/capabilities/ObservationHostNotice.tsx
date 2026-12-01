export function ObservationHostNotice() {
  return <details className="observation-host-notice">
    <summary>正式 N04 · 仅发送本次目标激活的问项 · 单条 user 消息</summary>
    <p>当前宿主发送原图、标注图、宿主指令和 JSON。JSON 包含任务、标注、激活问项的题级观察定义、完整结构化指引及输出字段声明（含字段说明），以及按配置选中的提示词资产。</p>
    <p>激活范围取决于本次命中的规则和目标。页面显示静态编排预览，场景的全局指令是预览角色。</p>
  </details>;
}
