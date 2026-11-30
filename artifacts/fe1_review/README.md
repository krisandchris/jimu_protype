# FE-1 能力中心验收

修前基线为 `da0573244ec95e7f599e8bf5da6287e68b1be162`。截图所验证的前端提交为 `f4d15989d0a2fb60aac21f23dc1ccb73dca2577f`。视觉基准为[工作台原型 V3.1](../../docs/ui/jimu_v3_1_workbench.html)。

## 本地重跑

在仓库根目录执行。依赖安装方式见[前端本地启动说明](../../frontend/README.md)。采集使用 Playwright 1.60.0 和 Chromium 148.0.7778.96，原型依赖可访问其 Tailwind CDN。

```bash
npm exec --yes --package=playwright@1.60.0 -- playwright install chromium
FE1_OUT="$(mktemp -d)" npm exec --yes --package=playwright@1.60.0 -- node artifacts/fe1_review/review.mjs --reference
```

脚本从仓库停车、口罩发布示例初始化临时 SQLite，启动真实 FastAPI 和 Vite，各用独立回环端口。运行结束清理临时数据和服务。设置 `JIMU_PYTHON` 可指定解释器。省略 `--reference` 时只重跑正式页面。省略 `FE1_OUT` 时写回本目录。

修前重跑使用 Git 归档中的原始应用，复用本地依赖。

```bash
fe1_base=da0573244ec95e7f599e8bf5da6287e68b1be162
fe1_archive="$(mktemp -d)"
git archive "$fe1_base" | tar -x -C "$fe1_archive"
ln -s "$PWD/frontend/node_modules" "$fe1_archive/frontend/node_modules"
FE1_OUT="$(mktemp -d)" FE1_APP_ROOT="$fe1_archive" FE1_SOURCE_REV="$fe1_base" \
  PYTHONPATH="$fe1_archive/src" npm exec --yes --package=playwright@1.60.0 -- \
  node artifacts/fe1_review/review.mjs --before
```

## 截图和逐图差异

五组均在 Chromium 实际操作后截图。PNG 为完整视口，DPR 1。原型列保留其右下角演示角标。

| 状态 | 原型 | 修前 | 修后 | 核对结果 |
| --- | --- | --- | --- | --- |
| 积木默认态 1440×900 | [PNG](reference/01_cap_blocks_1440.png) | [PNG](before/01_cap_blocks_1440.png) | [PNG](01_cap_blocks_1440.png) | 将无底色页头和三张独立分类卡片合成白色卡片，内含分段切换和带真实计数的分类标签。标题由 28px 改为 18px，页头到首个内容卡的间距由 110.59px 收到 16px。目录恢复约 1:2 双栏，并在选中行紧凑显示状态和精确版本。详情可见后端实际提供的提示词与 2 个输出字段。 |
| 算法视图 1440×900 | [PNG](reference/02_cap_algo_1440.png) | [PNG](before/02_cap_algo_1440.png) | [PNG](02_cap_algo_1440.png) | 修前点阵为 14px 且卡片撑满图面。修后使用 16px 的 `.dot-grid`，三层卡片在 576px 图内容区内居中，主体按双列布局。完整显示 27 字违规名称及两个字段胶囊，移除重复呈现的判定文本。修前点击问题只在算法视图替换右侧详情，修后进入积木视图的精确发布版本，且可从面包屑回图。 |
| 扩展工具零态 1440×900 | [PNG](reference/03_cap_tool_empty_1440.png) | [PNG](before/03_cap_tool_empty_1440.png) | [PNG](03_cap_tool_empty_1440.png) | 修前并列显示空目录和“选择资产”提示。修后用居中单卡呈现“当前暂无扩展工具（0）”和导入说明。复拍图的末级面包屑为“扩展工具”，选中的页签为“扩展工具 (0)”，与同次浏览器请求的真实目录计数一致。 |
| 精确引用弹窗 1440×900 | [PNG](reference/04_ref_modal_1440.png) | [PNG](before/04_ref_modal_1440.png) | [PNG](04_ref_modal_1440.png) | 修前展示纵排英文字段。修后采用原型的分隔信息行和浅色摘要块，明确展示类型、ID、版本与完整摘要。保留复制完整引用功能，并在底部提供关闭按钮。弹窗填充按钮采用品牌蓝 `#1D4ED8`，实测只出现一个。 |
| 侧栏折叠 1280×800 | [PNG](reference/05_collapsed_1280.png) | [PNG](before/05_collapsed_1280.png) | [PNG](05_collapsed_1280.png) | 64px 折叠宽度与原型一致。折叠操作从底部移入约 49px 高的品牌栏，内容从 x=88px 开始，匹配原型。发布详情、输出表头及底部版本操作完整落在视口内。 |

原型使用自己的示例资产、导航和操作组。正式页面显示实际导入的声明、现有工作台导航及已有操作。原型中的新建资产和新建首个扩展工具在当前能力 API 缺少创建入口，工具空态提供资产库导入方向。评测值、消费规则、归属人和审计信息依赖数据来源，样例页面按当前 API 返回的数据呈现。

## 图 03 采集时序复验

原候选 `5fe5d82399b46d62d733a699de1f9faf622a3392` 的脚本可复现交付图中的瞬态路径“观察问题”。稳定后的实际页面显示“扩展工具”，本次仅修改采集脚本和证据。脚本点击后以 `waitForFunction` 可重试地同时检查可见的末级面包屑、选中页签和空态标题，并在截图前后核对同一状态。机读字段 `states.03_cap_tool_empty_1440.toolEmptyEvidence` 同时记录该次浏览器 `GET /api/v1/capabilities` 返回 HTTP 200、实际工具 0 条。[正式 DOM](dom.json)

用上面的 `--reference` 命令在临时输出目录复验。新图 03 与独立审查留存的稳定图字节一致，另四张正式图和五张原型图与上次提交字节一致。已逐图查看原型、错位图和复拍图，只更新正式图 03 及其 DOM 状态。定向复验同时通过 `node --check artifacts/fe1_review/review.mjs`、`npm run typecheck`、`npm test -- src/capabilities/Center.test.tsx`（6 例）和 `npm run build`。

## 数据和检查结果

- [修前 DOM 与原型数据](before.json)记录基线和参考图页头坐标。[正式 DOM](dom.json)逐状态记录可见按钮、计算样式、文本行数、节点位置、空态计数与浏览器错误。
- 目录由 `parking_release()` 与 `mask_release()[0]` 发布。初始选中 `parked_bicycle_geometry@1`（已发布）。算法选中 `parking_outside_marked_bay@1`。进入图中问题节点、打开引用并读取到 `parked_bicycle_geometry@1` 和 `sha256:8a61160257ef5b1a0f489acdf0553bd9012b42391bf7254cd5a1f8ffe8bb04c9`，与规则锁一致。真实能力目录中 tool 数量为 0。
- 两种视口的 `scrollWidth` 分别为 1440 和 1280。画布为 `#F5F7FA`，侧栏为 `#F8FAFC`。正式五态的禁止词和左右下角浮卡命中均为 0，浏览器 `console.error` 和 `pageerror` 均为 0。
- 积木、弹窗背景、折叠三态各有 3 个单行横排表头和 2 个详情操作，最大高度均为 34px。算法图与工具空态无表头和详情操作。已发布字段表无逐行编辑按钮。脚本在截图后用真实 API 派生隔离草稿，在两种视口各检查 2 个行操作按钮，最大高度 28px。图标按钮按一行计并核对各自的无障碍标签。
- 定向验证为 `npm run typecheck`、`npm test -- src/capabilities/Center.test.tsx`（6 例通过）、`npm run build`、上述两种 Playwright 采集命令及 `git diff --check`。本次为 L1 纯前端与验收资料变更。当前前端无 lint 脚本。未执行全量回归（留待里程碑签收）
