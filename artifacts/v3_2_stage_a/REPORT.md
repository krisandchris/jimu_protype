# 工作台 V3.2 阶段 A

| 提交 | SHA |
| --- | --- |
| 施工起点 | `c3b2be72e45f52eebd26adbde4e95b9b63fab449` |
| 原型及现行规范基线 | `e49a76f8565b8184a6a56378bde06de7acdb437c` |
| 独立审测通过的方案修订 | `7225e8385fe28bbe787a4a6436824dad55661fa5` |
| 阶段 A 产品 | `d11540c03bba82cd31de1504095657851cdde49d` |
| 签收并提交的产品树 | `957764d43473317734a16e590819920347c27c24` |

原型、批准方案、OpenAPI 与本地已签发目录的 SHA-256 见 [输入清单](inputs.txt)。提交前从暂存树导出候选，Python 从该候选加载源码并运行测试，Vite 从同一树启动。门禁脚本在开始、生成 API 后和结束三次以独立 Git 索引比对实际文件。提交后的 Git tree SHA 与待验树相同。文件清单及字节校验见 [基线文件](baseline-files.tsv)、[产品文件](product-files.tsv) 和 [提交核对](commit-proof.log)。

## L3 门禁

用户明确授权阶段提交前运行 L3。门禁使用默认主环境 Python 3.11.14、Pydantic 2.14.4、FastAPI 0.165.0、Node 20.19.6。在持久会话内依次执行。早期候选的完整运行也保留独立日志，最终产品验收仅采用最终候选的结果。

| 实际命令 | 退出状态和结果 |
| --- | --- |
| `ruff check src/ tests/` | 0，全部通过 |
| `mypy --strict src/` | 0，120 个源文件 |
| `pytest -q tests/architecture/test_layer_boundaries.py` | 0，59 项通过 |
| `pytest -q` | 0，1055 passed, 1 warning in 391.67s |
| `python -m jimu.contracts.verify_schemas` | 0，226 份 Schema 与 17 对黄金夹具通过 |
| `npm run generate:api` | 0，生成后 Git 字节比对无差异 |
| `npm run check:api` | 0 |
| `npm run typecheck` | 0 |
| `npm run build` | 0 |
| `npm test` | 0，2 个文件、9 项通过 |

[最终门禁原始日志](gates.log.gz) · [早期候选原始日志](gates-first-candidate.log.gz)

## 浏览器走查

真实 Vite 与 FastAPI 搭配 Playwright 1.60.0 Chromium 148.0.7778.96。同一实际读取的后端目录保存了三个已签发规则，后端返回缺评测、点位未接入的语义。没有请求拦截或模拟响应。三种尺寸都走查七个入口，各页一个主标题，文档和主区无横向溢出，页面异常、控制台错误、失败 HTTP 与业务写入均为 0。另查 390×844 抽屉支持 Escape 和焦点归还。

| 尺寸 | 总览宽度（之前 → 现在） | 总览截图 | 搜索及详情 | 问项披露 |
| --- | --- | --- | --- | --- |
| 1280×800 | 1060 → 1060 px | [之前](browser/1280x800/before-overview.png) · [现在](browser/1280x800/after-overview.png) | [搜索与历史](browser/1280x800/after-overview-search-history.png) · [精确规则 AST 折叠](browser/1280x800/after-exact-rule.png) | [之前](browser/1280x800/before-capabilities.png) · [现在](browser/1280x800/after-capabilities.png) |
| 1440×900 | 1220 → 1220 px | [之前](browser/1440x900/before-overview.png) · [现在](browser/1440x900/after-overview.png) | [搜索与历史](browser/1440x900/after-overview-search-history.png) · [精确规则 AST 折叠](browser/1440x900/after-exact-rule.png) | [之前](browser/1440x900/before-capabilities.png) · [现在](browser/1440x900/after-capabilities.png) |
| 1920×1080 | 1440 → 1700 px | [之前](browser/1920x1080/before-overview.png) · [现在](browser/1920x1080/after-overview.png) | [搜索与历史](browser/1920x1080/after-overview-search-history.png) · [精确规则 AST 折叠](browser/1920x1080/after-exact-rule.png) | [之前](browser/1920x1080/before-capabilities.png) · [现在](browser/1920x1080/after-capabilities.png) |

三张统计卡在三个桌面视口同排，三个算法各一条主行，每条主行和展开的版本行各有一个详情。搜索在清单栏内，验证了精确 ID、大小写和空态。详情链接锁定 ID、版本和摘要，浏览器刷新、前进与返回可回放。从总览打开详情后退回保留当前会话搜索，规则编辑期间前后退由既有未保存守卫保护。问项折叠时没有发出预览请求，展开后才读取。实跑了规则试算并核对 Trace 折叠，场景详情的签发快照 JSON 折叠。能力页展开预览后在 1280 与 1440 宽度发生内容区滚动，顶栏位置保持为 0。1920×1080 下该内容可在一屏内显示。

[浏览器断言数据](browser/results.json) · [实际总览响应](browser/overview-source.json) · [移动尺寸](browser/mobile-overview.png) · [复验说明](REPRO.md)

## 阶段分界

A 使用现有 API 和签发数据。有证据的上线指标、待部署和待达标沿用现行后端投影。当前可复验源提供已签发场景与规则声明，现场回流、正式上线证据及场景已编译节点载荷没有配置。浏览器证据因此覆盖可实际验证的声明链路、试算和无源页面。生产静态托管需按 [前端说明](../../frontend/README.md) 为页面路径配置 SPA 回退。

B 负责独立 Agent／手建和能力编辑，C 负责评测四页与报告门禁持久化，D 负责场景与六节点交接，E 负责回流、四类影响与端到端签收。
