# 工作台 V3.2 阶段 A 修订

产品提交 `86fed7a16068090a849c01b856c1df39a4b42583`，树 `1ba4af30263404637ed6c1ef1d6736c6aeca78d0`。原 HOLD 针对 `d11540c`，历史证据提交为 `5eb5121`。本轮修订范围为总览表格、历史项状态与焦点，以及已签发场景详情的导航。

## 三项反例

| 视口 | 修订前 PageDown，主区／表格滚动 | 修订后 PageDown，主区／表格滚动 | 长清单截图 |
| --- | --- | --- | --- |
| 1280×800 | 399／0 px | 0／399 px | [前](browser/1280x800/before-pagedown.png) · [后](browser/1280x800/after-pagedown.png) |
| 1440×900 | 299／0 px | 0／299 px | [前](browser/1440x900/before-pagedown.png) · [后](browser/1440x900/after-pagedown.png) |
| 1920×1080 | 83／0 px | 0／83 px | [前](browser/1920x1080/before-pagedown.png) · [后](browser/1920x1080/after-pagedown.png) |

- 长清单来自配置副本的实际部署、三个已签发算法及三版口罩规则。各视口展开全部历史，修订前搜索、筛选和表头被主区滚出。修订后清单卡延伸到工作区底部，TopBar、搜索、筛选和表头可见，滚动后仍可使用搜索与筛选。移动端通过键盘横滚，页面外框未横向溢出。[移动端截图](browser/mobile-horizontal.png)
- 场景搜索打开精确发布项，旧版地址停留在 `/scenes`，从直接详情返回仍保留精确 URL 和多余返回按钮，刷新又打开详情。修订后列表进入详情只新增一条 history 记录，完整 ID、版本和摘要随地址保存。详情刷新、浏览器后退、列表刷新、浏览器前进和 TopBar 返回均通过；返回保留原检索值且列表无多余返回按钮。直接访问详情后的返回替换当前项。[旧列表打开的详情](browser/1440x900/before-scene-open.png) · [新详情](browser/1440x900/after-scene-open.png) · [新列表返回](browser/1440x900/after-scene-list-return.png)
- 总览旧版刷新详情后返回丢失检索和历史展开状态，焦点落在 BODY。修订后三个视口均恢复各自历史项的检索、筛选、展开和表格位置，键盘入详情及刷新时聚焦 TopBar 标题，返回实际触发的链接。受控数据库换为真实旧目录后，原触发的 v3 消失而 v1 可见，三个视口均回退到总览搜索。单独的两份总览历史项保持各自状态，夹在中间的场景列表也保留自己的搜索。规则编辑时继续编辑与丢弃确认实测均通过。[旧返回](browser/1440x900/before-overview-return.png) · [新返回](browser/1440x900/after-overview-return.png) · [缺少原触发器](browser/1440x900/after-missing-trigger.png)

Chromium 148.0.7778.96 使用实际 Vite、FastAPI 和签发目录。修订后七模块桌面走查保持单 H1，无主区横向溢出，模型预览与链路说明的操作通过。浏览器结果记录两边的原始几何、URL、焦点、控制台异常与请求，业务写入为 0。[浏览器原始结果](browser/results.json) · [复验步骤](REPRO.md)

## L3 门禁与树身份

用户明确授权阶段修订前执行全部 L3 与前端门禁。默认环境 Python 3.11.14、Pydantic 2.14.4、FastAPI 0.165.0、Node 20.19.6。持久终端从暂存树导出候选，门禁开始、API 生成后、结束时核对字节，提交后产品树相同。

| 命令 | 退出码与结果 |
| --- | --- |
| `ruff check src/ tests/` | 0 |
| `mypy --strict src/` | 0，120 个源文件 |
| `pytest -q tests/architecture/test_layer_boundaries.py` | 0，59 项通过 |
| `pytest -q` | 0，1055 passed, 1 warning in 406.79s |
| `python -m jimu.contracts.verify_schemas` | 0，226 份 Schema 和 17 对黄金夹具 |
| `npm run generate:api` | 0，生成后字节一致 |
| `npm run check:api` | 0 |
| `npm run typecheck` | 0 |
| `npm run build` | 0 |
| `npm test` | 0，3 文件、13 项通过，含 4 项新增 Shell 回归 |

[原始门禁日志](gates.log.gz) · [提交字节核对](commit-proof.log) · [变更文件](product-files.tsv)

固定的受控来源用于复现，不代表现场覆盖。本轮修改局限于前端。冻结目录、历史证据、API 及后端业务字节校验一致。B–E 专属流程仍按批准方案分别交付。
