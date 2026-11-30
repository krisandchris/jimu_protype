# FE-3 R3 返工与复验

产品 `006bf40fbe46b5891f699032c199252c1ae4799e`，源码树 `0e8505080e788398a277bd68d9bc59be0432d725`。前版产品 `2acd288e`、证据 `c3fd38a9`。本轮仅改产品文件 [Scenes.tsx](../../../frontend/src/validation/Scenes.tsx)。原型、四层、API、生成契约、样例和 Python 测试保持同一输入。[前版证据](../r1-r2/README.md) · [独立 HOLD 原件副本](./independent-hold.tar.gz)

## 初始失败与首轮修复

独立复审两尺寸均复现。事务内结构拒绝或版本冲突后，旧原文的普通核证返回 `ready=true`，向导再次允许确认原文。R3 首轮将事务拒绝随场景草稿保留。版本冲突按场景标识与版本持续阻断。结构拒绝保留事务诊断，直到新鲜候选的服务端核证通过，且实际替换了诊断中的精确引用或相关资产版本。无关编辑、同一原文的迟到核证和手动重验都不能恢复签发控制。Step 4、继续按钮和实际确认入口使用同一条件。

结构恢复由已有资产库及候选接口锁定正式问项 v2 与规则 v4。浏览器夹具只在 R3 专用库登记替代版本。两版的评测样本由真实 WP-A1 以同一登记标注重放，产品未生成内容哈希或自行判定门禁。版本恢复通过既有列表接口确认新版本可用，再生成新候选并重新核证。原先门禁拒绝继续直接展示事务返回的 `ReleaseGate`。

## 两尺寸结果

| 情形 | 阻断期间 | 真实恢复 |
| --- | --- | --- |
| `gate_rejected` | 真实 409，保留门禁 B 缺报告及 Step 4 禁用。没有自动再请求核证，浏览器只发起原有一次写请求。拒绝前后发布、引用索引及 Bundle 投影相等。 | 本项保留既有处理。原六态主流程另外复验了补齐报告后正常签发并编译。 |
| `snapshot_rejected` | 正式弃用问项 v1 后，真实 409 保留 `lifecycle_not_published`、路径、说明、精确引用和候选摘要。重新交付原始候选回包，真实 FastAPI 对旧原文返回迟到的 `ready=true`，界面依旧保持阻断。增选无关类别再验也保持诊断。两种阻断时段分别触发两处禁用按钮，签发请求数仍为 1，持久投影不变。 | 保留原场景 v1，切换同类别规则到 v4。新签发引用 `person_mask_observation@2`，排除被拒的 v1。真实核证、签发、精确回读均为 200，回读与签发一致。 |
| `library_conflict / revision_conflict` | 独立操作者真实占用 v1 后返回 409。旧原文和加入无关已签发类别的候选都返回 `ready=true`，界面仍保留冲突、禁用 Step 4 与继续、隐藏确认且不显示「两项门禁通过」。尝试输入已被占用的 v1 由列表核对拒绝。签发请求数保持 1，持久投影不变。 | 改用服务端列表未占用的 v2 后重建候选并核证，收到真实签发 200。按精确版本回读与签发一致。 |

两种恢复分别只新增一条发布、九条精确引用索引，既有记录保持一致。R3 三个独立浏览器上下文每尺寸各有一条预期 409 的 console 诊断，`pageerror`、`requestfailed` 均为零。R1 对迟到回执归属、R2 三类契约及原六态重新通过。正常流程零错误。浏览器整套退出 0。R3 产品共返工一轮。

| R3 实拍 | 1440×900 | 1280×800 |
| --- | --- | --- |
| 缺报告拒绝 | [截图](./browser/r3/gate_rejected-blocked_1440.png) | [截图](./browser/r3/gate_rejected-blocked_1280.png) |
| 结构拒绝保留 | [旧原文通过后](./browser/r3/snapshot_rejected-old-ready-blocked_1440.png) · [无关编辑](./browser/r3/snapshot_rejected-unrelated-blocked_1440.png) | [旧原文通过后](./browser/r3/snapshot_rejected-old-ready-blocked_1280.png) · [无关编辑](./browser/r3/snapshot_rejected-unrelated-blocked_1280.png) |
| 替换精确问项并签发 | [第四步](./browser/r3/snapshot_rejected-corrected-ready_1440.png) · [签发](./browser/r3/snapshot_rejected-recovered_1440.png) | [第四步](./browser/r3/snapshot_rejected-corrected-ready_1280.png) · [签发](./browser/r3/snapshot_rejected-recovered_1280.png) |
| 版本冲突保留 | [旧原文通过后](./browser/r3/library_conflict-old-ready-blocked_1440.png) · [无关编辑](./browser/r3/library_conflict-unrelated-blocked_1440.png) | [旧原文通过后](./browser/r3/library_conflict-old-ready-blocked_1280.png) · [无关编辑](./browser/r3/library_conflict-unrelated-blocked_1280.png) |
| 改用可用版本并签发 | [第四步](./browser/r3/library_conflict-corrected-ready_1440.png) · [签发](./browser/r3/library_conflict-recovered_1440.png) | [第四步](./browser/r3/library_conflict-corrected-ready_1280.png) · [签发](./browser/r3/library_conflict-recovered_1280.png) |

[1440 按钮、原始 HTTP、精确诊断与 SQLite](./browser/r3-1440.json) · [1280 按钮、原始 HTTP、精确诊断与 SQLite](./browser/r3-1280.json) · [原六态及增量 70 张实拍与原始 DOM 校验清单](./browser/SHA256SUMS) · [原始 DOM 归档](./browser/raw-dom.tar.gz)

## 命令和复跑

L1 前端修订。在固定源码树执行 `npm run typecheck`、`npm run build`、`npm test`，均退出 0，9 项 Vitest 通过。Node 20.19.6、npm 10.8.2。两版后端门禁与生成契约沿用前版，输入相同并经路径差异核对。未执行全量回归（留待里程碑签收）。[前端命令日志](./gates.log) · [前版后端门禁](../r1-r2/gates.log)

```sh
cd frontend
npm run typecheck && npm run build && npm test
cd ..
node --check artifacts/fe3_review/review.mjs
node --check artifacts/fe3_review/scene-publish-recovery.mjs
.venv/bin/python -m py_compile artifacts/fe3_review/serve.py
FE3_PRODUCT=006bf40fbe46b5891f699032c199252c1ae4799e \
FE3_PLAYWRIGHT=/home/hy/.npm/_npx/11e6a5b3df3e7c31/node_modules/playwright/cli.js \
FE3_TAILWIND_CDN=/tmp/fe1-tailwind-cdn.js \
FE3_OUT=/tmp/fe3-r3-replay \
node artifacts/fe3_review/review.mjs
```

Chromium 148.0.7778.96、Playwright 1.60.0、FastAPI 0.165.0、Pydantic 2.14.4。两种尺寸及 R3 专用阶段分别使用隔离的 FastAPI、Vite、SQLite 和工程锁。本轮结构恢复覆盖明确指向精确资产的事务拒绝。缺少诊断归属的结构拒绝在界面继续阻断。后续独立 Test 由协调者安排。[浏览器日志](./browser/browser.log)
