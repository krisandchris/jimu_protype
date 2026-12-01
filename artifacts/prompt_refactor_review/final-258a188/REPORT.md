# 结构化提示词 Diff 第二轮返工

产品候选 `258a188d5aa126383a9445d8ca33e8903c232825`。薄 API 使用比较入口已经读取的两版精确问项，将各自的 `structured_prompt` 序列化成键序稳定的缩进 JSON 后做行级 Diff。数字键、数组索引、空对象与空数组的结构得到保留。现有影响页直接展示修正后的 `diff.prompt_diff`。 [最终八图入口](../README.md)

## ① 门禁级别

L1。生产变更局限于影响 API 的问项投影，另有定向 API 测试和验收证据。

## ② 变更文件

- `src/jimu/api/inspection.py`。仅覆盖问项影响回执中的提示词专属 Diff，沿用原有精确引用、下游影响、字段差异和观察编排比较。
- `tests/api/test_capabilities.py`。在真实公开影响 HTTP 路由覆盖对象→数组、反向、空容器、容器与叶子同改和相等对照。
- `artifacts/prompt_refactor_review/README.md` 和 `final-258a188/`。新入口直接链接最终八图及报告，原有路径和文件字节均保留。

## ③ 实测

| 检查 | 结果 |
| --- | --- |
| 主环境 Ruff 和严格 mypy | 通过 |
| `pytest -q tests/api/test_capabilities.py` | 11 通过 |
| `npm --prefix frontend run check:api` | 已有 OpenAPI 与 TypeScript 生成物一致 |
| 两视口真实浏览器 | 通过。五种结构对照从公开接口返回，提示词专属 Diff 与页面代码行逐行一致。相等对照无提示词差异 |
| 等长题级指引替换 | 两视口均显示 178→178、变化 0 字及删增正文 |
| 归属、草稿和正式宿主边界 | 同候选重放通过，保留精确逐行归属、带基线的未保存工作副本及宿主激活范围。实际 M3.1/2 Bundle `sha256:f528a6b4c076e72e23a0c08cfcab5177cbd2f2d6b7987eef00f2af2908c7fb6c` 同时用于场景回读和现有宿主离线序列化，线上模型调用为 0 |
| 保护路径与服务 | 冻结契约、WP-A1/A2/A345 样本、视觉原型、控制面、编译/运行核心和宿主与原基线逐路径比较一致，原验收 Vite 和 FastAPI 均返回 200 |

数字键对象 `{"0":"同一叶子"}` 变为数组 `["同一叶子"]` 时，API 和页面均显示带花括号的删除行和带方括号的新增行，叶子语义与编排预览字数保持原值。提示词专属 Diff 比较完整保存模板，编排字符数继续按投影文本的 Unicode 码点计算。 [定向命令日志](focused-gates.log) · [主页面 DOM/API](dom-api.json) · [结构对照 DOM/API](shape-dom-api.json) · [现有宿主线包](offline-wire.json)

取证初次运行遇到版本下拉框与关联规则区的同名标签，随后精确匹配也因原生标签含选项文本未命中。将定位限定为 `select` 后，固定候选的两视口五例全部通过。 [最终浏览器日志](shape-browser.log)

### 复验入口

从候选工作树启动临时 FastAPI，沿用 [首轮返工的种子脚本](../../prompt_refactor_rework/serve.py)，依赖主环境和 `PYTHONPATH=src:.`。本轮 FastAPI 监听 18126，独立 Vite 监听 15186 并将 `/api` 转发到 18126。向 `/api/v1/scenes/compile` POST `{"ref": <临时目录 identity.json 内容>}`，在同一临时目录运行 [离线脚本](../../prompt_refactor_rework/offline_wire.py)，把输出保存为证据目录中的 `offline-wire.json`。用 `JIMU_REVIEW_URL=http://127.0.0.1:15186`、`JIMU_REVIEW_OUTPUT=artifacts/prompt_refactor_review/final-258a188` 和本机 `JIMU_PLAYWRIGHT` 运行 [主交互脚本](../../prompt_refactor_rework/review.mjs)。先将两个视口的 `03-impact.*` 重命名为 `06-impact-equal-text.*` 留证，再运行 [结构对照脚本](shape.mjs) 生成最终 `03-impact.*`，其 DOM 对应 `shape-dom-api.json`。

## ④ 交接

未执行全量回归（留待里程碑签收）

此前中断及 41% 记录保留，独立终测由协调者在本固定候选复审通过后派发。
