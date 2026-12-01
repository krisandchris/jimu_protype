# 阶段 B N04 返修

以独立审查固定的 `feac98a71164e29a8868fe9a015ffcef63015051` 为修前产品。保留原始 [HOLD 报告](hold/REPORT.md)、[复现脚本](hold/physical/independent.py)、[运行日志](hold/physical/independent.log)、[V1 原文](hold/physical/multi-v1-wire.json) 与 [V2 原文](hold/physical/multi-v2-wire.json)。原报告及其主要引用材料按原字节归档。

## 业务指引与平台资料

- V2 依序处理 `observation_definition`，再处理 `task`、`instruction`、`instructions`、`inspection_criteria`、`sections`、`uncertainty`、`text`。业务字段接受字符串或有序字符串数组。单个 section 或数组中的 section 也可以用对象承载 `text`。去除边缘空白并按首次出现保留相同文本。
- 版本、引用、名称、说明、生命周期、审计、`editor_notes`、`internal_only` 与 `metadata` 等平台成员保存在声明及其审计路径，业务投影排除整个成员及子树。字段 `description` 是约束中的业务说明，保持随字段发送。平台级 `description` 只留在资产契约。配置选定的宿主提示资产同样经过显式选择和投影。完整键表见 [投影实现](../../src/jimu/prompt_text.py)。
- 开放 JSON 中的未知成员和已知键的非法形状保留原声明，预览给出 JSON Pointer 与诊断代码。正式 V2 只验证本图激活问项及已选择的提示词资产，遇到诊断时返回 `N04_UNMAPPED_PROMPT`、资产版本、问项索引和指针，停止该图 N04 派发。未激活问项仍可在全目录编排预览核对。[实际失败记录](physical/negative-diagnostic.json)。

## 正式请求与编排

[同一逻辑请求核对](physical/same-logical.log) 使用历史归档的不可变逻辑请求，修前修后保持相同图像、部署摘要、逻辑摘要和问项目录摘要。[修前 V2](physical/same-logical-before-v2.json) · [修后 V2](physical/same-logical-after-v2.json)。另用各自匹配的渲染器版本锁完成真实宿主、编译、图执行、双 PNG 和受控离线传输。[修后实际 V1 原文](physical/multi-v1-wire.json) · [修后实际 V2 原文](physical/multi-v2-wire.json) · [执行日志](physical/capture.log)。

| 核对项 | 修后实际 V2 验证 |
| --- | --- |
| 激活范围与顺序 | 目录三问项，业务内容激活两个。按目标顺序有 `(0,0)`、`(0,1)`、`(1,0)`、`(1,1)` 四个任务。标注索引为 0、1。 |
| 题级判据 | 问项 0、1 各自包含排除地缝假边界和区分电线阴影的判据，和资产预览及场景编排一一相等。 |
| 字段约束 | 完整字段数组与修前 V2 相等。字段键、值类型、必填、空值、未知值、嵌套字段、业务说明均按锁定目录投影。 |
| 图像归属 | 唯一 user 消息先放原图后放同坐标标注图。两张附件与修前字节相等、与同次归档的附件摘要逐一匹配。 |
| 平台 ID 及版本 | 资产 ID、question_ref、精确版本和内容摘要均排除在推理文本外，任务只携带必须的数值索引。 |
| 管理说明及 editor_notes | 资产名称和管理描述原文均排除。模板中的 editor_notes 键与业务哨兵 `PLATFORM-ONLY` 均排除。 |
| 未激活问项 | 问项 2 的任务定义、指令和文本均排除在正式请求外，保留于静态编排目录。 |

[问项 0 预览](physical/question-0-preview.json) · [问项 1 预览](physical/question-1-preview.json) · [场景编排预览](physical/scene-preview.json) · [图像编码记录](physical/v2-encoding.json)。

## 兼容性与浏览器

修后 V1 沿用已签发渲染器引用，并与原 V1 实际请求逐字节相等。旧 V1 和旧 V2 的独立归档均经当前回放 CLI 成功读取，V2 新版绑定继续要求精确渲染器匹配。[V1 引用](physical/v1-identity.json) · [原锁及派发键逐项比较](physical/v1-lock-comparison.json) · [回放日志](physical/replay-cli.log)。

三个尺寸 1280×800、1440×900、1920×1080 使用隔离 Vite、FastAPI 和 Chromium。测试从真实目录读取两条精确问项、展开预览、在草稿输入未支持的内容并核对可见指针。完整阶段 B 浏览器路径也逐尺寸复验。[N04 浏览器结果](browser/n04-browser.json) · [完整浏览器回放](browser/results.json) · [复验步骤](REPRO.md)。

试验使用仓库测试数据和受控离线客户端。线上模型、生产 Agent 和现场 N05 执行仍待验证。

## 门禁与提交
本轮按明确授权执行 L3。产品及候选树见 [提交核对](commit-proof.log)，13 个产品文件见 [变更清单](product-files.tsv)。同一候选树的 Ruff、mypy strict、架构 59 项、完整 Python 回归 1,060 项（1 条告警）、Schema 导出、API 生成及同步、TypeScript、构建和 Vitest 14 项均通过。能力中心定向 6 项、算法工作台定向 4 项均通过。两个三视口回放均以 0 退出。准确命令和退出码见 [L3 日志](gates.log.gz) 与 [摘要](gates-summary.txt)。前端诊断呈现参考 Modern Web Guidance。
