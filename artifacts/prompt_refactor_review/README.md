# 观察提示词验收

**当前产品候选 `92d9ff0`。** 本轮复验覆盖双环境严格 mypy、公开预览 API 和生成契约。[兼容修复报告](compat-92d9ff0/REPORT.md)

**查看最新实拍。** 以下八张 PNG 来自候选 `258a188d5aa126383a9445d8ca33e8903c232825` 的真实 FastAPI、Vite 和 Chromium，归档于证据提交 `14563a5`。版本影响截图显示数字键对象替换为数组，叶子文本相同。

| 页面 | 1440×900 | 1280×800 |
| --- | --- | --- |
| 观察问题详情与双 Tab | [截图](final-258a188/1440x900/01-observation.png) | [截图](final-258a188/1280x800/01-observation.png) |
| 精确依赖抽屉 | [截图](final-258a188/1440x900/02-dependencies.png) | [截图](final-258a188/1280x800/02-dependencies.png) |
| 版本影响与结构化提示词 Diff | [截图](final-258a188/1440x900/03-impact.png) | [截图](final-258a188/1280x800/03-impact.png) |
| 场景联合预览与逐行归属 | [截图](final-258a188/1440x900/04-scene.png) | [截图](final-258a188/1280x800/04-scene.png) |

[实拍报告与复验命令](final-258a188/REPORT.md) · [主页面 DOM 和 API](final-258a188/dom-api.json) · [结构化 Diff DOM 和 API](final-258a188/shape-dom-api.json) · [实拍校验值](final-258a188/SHA256SUMS)

## 历史记录

- 首轮候选 `4098711` 的报告、PNG 和 DOM 原样保留在本目录原有路径。[首轮报告](REPORT.md) · [首轮全量中断日志](gates.log)
- 首轮返工候选 `1b0cbd7` 的报告和截图仍可独立复验。[首轮返工报告](../prompt_refactor_rework/REPORT.md)
