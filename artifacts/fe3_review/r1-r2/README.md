# FE-3 独立审查问题返工

产品 `2acd288ec93c24fddee0decf097894bfcfdb1623`，源码树 `2628258711dc67b3f74f30837c334896fe5898f3`。原产品 `52ff7b2d`、原开发实测 `f6f6643e`。[原开发实测](../authorized/README.md) · [独立 HOLD 原件副本](./independent-hold.tar.gz)

## R1 场景导航与晚到的响应

初始审查在两种尺寸复现迟到的甲签发或编译回包，将已进入的乙详情切回甲。第一轮产品修复将展示状态和操作状态解耦。签发完成按精确身份更新列表、清除对应草稿。编译按精确引用回读并核对当次 Bundle。修改当前详情前，两个回调均核对发起时的导航实例。相同身份的待处理按钮保持不可重复派发，其他场景可独立操作。

增量驱动在真实服务已生成回执后暂缓向浏览器交付请求。签发和编译两条路径分别离开甲、打开乙，并比较放行前后的标题、面包屑和正文。编译测试再单独暂缓精确回读。额外正例用同一个甲的两个导航实例和实际的第二份编译件验证，新的页面在放行旧回读后仍保持两份最新回执。直接请求第二份编译件与浏览器派发次数分开记录。

两视口首轮通过。乙始终为 `nonmotor_parking@1`，且精确回读与签发前完全相等。甲 `review_write_race@1` 只新增一份发布和六条引用索引，列表草稿在回执到达后转为已签发。每个视口的浏览器派发 1 次签发、2 次编译、7 次精确回读。重进甲时，M3.1/2 和 M2.2/1 的真实包都已出现，放行旧的单包回读后仍保留两份。正常浏览器诊断均为零。

| R1 状态 | 1440×900 | 1280×800 |
| --- | --- | --- |
| 乙在甲签发回包前与回包后 | [前](./browser/r1/publish-b-before_1440.png) · [后](./browser/r1/publish-b-after_1440.png) | [前](./browser/r1/publish-b-before_1280.png) · [后](./browser/r1/publish-b-after_1280.png) |
| 乙在甲编译回包前、编译回包后与精确回读后 | [前](./browser/r1/compile-b-before_1440.png) · [编译后](./browser/r1/compile-b-after-compile_1440.png) · [回读后](./browser/r1/compile-b-after-exact-read_1440.png) | [前](./browser/r1/compile-b-before_1280.png) · [编译后](./browser/r1/compile-b-after-compile_1280.png) · [回读后](./browser/r1/compile-b-after-exact-read_1280.png) |
| 同一个甲的新实例处理旧回读 | [重进](./browser/r1/same-a-reopened_1440.png) · [旧回读后](./browser/r1/same-a-after-old-read_1440.png) | [重进](./browser/r1/same-a-reopened_1280.png) · [旧回读后](./browser/r1/same-a-after-old-read_1280.png) |

[R1 HTTP、数据归属和 SQLite 1440](./browser/r1-1440.json) · [R1 HTTP、数据归属和 SQLite 1280](./browser/r1-1280.json)

## R2 发布冲突契约

初始独立证据记录同版本异内容时实际返回 409 字符串，而该方法没有专属发布冲突联合契约。第一轮将 `publishScene` 409 声明为 `ScenePublishConflict`。前端生成类型和 API 客户端按 `detail.kind` 识别三类回执。门禁拒绝保留 `ReleaseGate`，结构拒绝保留原始 `SnapshotIssue[]`，资产库冲突保留 `code`，其中同版本写冲突为 `revision_conflict`。发布与编译仍由原始库及编译器决定。

定向测试验证 OpenAPI 的鉴别属性、三个成员和三种实际输出。临时库的并发前提由两份成功核证候选模拟，通过顺序提交检查冲突，随后用原文重投并按精确引用回读。另在候选生成后弃用一个问项，验证事务内结构诊断及拒绝前后持久投影相等。

两环境定向用例和两视口后的真实 API 首轮通过。`typed_conflict@1` 两份候选拥有不同摘要 `sha256:1fcaf79efa68196210d0abc2bcb537ef4fb33c2b4fac8ab8c76f8300b6964921` 与 `sha256:a8953576d8f00d751ab1de9858243771375ede681faccf0a297a1d7fdfbe1120`。两份校验均通过，发布依序 200、409，冲突明确为 `library_conflict / revision_conflict`。首份原文重投及精确回读相等。事务重验的弃用问项回执保留一条 `lifecycle_not_published` 及完整问项引用，缺报告保留 `gate_rejected` 及 `missing` 门禁行。所有拒绝前后发布、场景索引和编译件投影相等。

[R2 原始 HTTP、OpenAPI 和 SQLite 1440](./browser/r2-1440.json) · [R2 原始 HTTP、OpenAPI 和 SQLite 1280](./browser/r2-1280.json)

## 门禁与复跑

本轮工单明确授权 L3。共六个产品文件变更，见 `git show --name-only 2acd288`。原型、冻结契约、黄金向量、控制面、编译层、运行面和共享契约路径均通过差异核对。

```sh
cd frontend
npm run generate:api
npm run check:api
npm run typecheck && npm run build && npm test
cd ..
bash artifacts/fe2_review/gates.sh "$PWD/.venv" /tmp/jimu-ui-api-py27
```

双 Python 环境各执行 `ruff check src/ tests/`、`mypy --strict src/`、`pytest -q tests/architecture/test_layer_boundaries.py`、`pytest -q`、`python -m jimu.contracts.verify_schemas`。门禁日志记录了 SHA、树、依赖版本、执行命令及实际退出码。

| 环境 | 实际结果 |
| --- | --- |
| Node 20.19.6，npm 10.8.2 | 主环境再生成、`check:api`、类型检查、构建和 9 条 Vitest 均退出 0 |
| Python 3.11.14，Pydantic 2.14.4，FastAPI 0.165.0 | 五项均退出 0，层边界 59 条，全量 1041 条（333.84s） |
| Python 3.11.14，Pydantic 2.7.0，FastAPI 0.115.14 | 五项均退出 0，层边界 59 条，全量 1041 条（538.32s） |

[门禁摘要](./gates.log) · [完整命令输出](./gates.full.log.gz)

```sh
node --check artifacts/fe3_review/review.mjs
node --check artifacts/fe3_review/scene-regressions.mjs
FE3_PRODUCT=2acd288ec93c24fddee0decf097894bfcfdb1623 \
FE3_PLAYWRIGHT=/home/hy/.npm/_npx/11e6a5b3df3e7c31/node_modules/playwright/cli.js \
FE3_TAILWIND_CDN=/tmp/fe1-tailwind-cdn.js \
FE3_OUT=/tmp/fe3-r1-r2-replay \
node artifacts/fe3_review/review.mjs
```

浏览器使用 Chromium 148.0.7778.96、Playwright 1.60.0、本地 Vite 7.3.8、主环境 FastAPI，以及每尺寸单独的 SQLite。实际运行退出 0。六态直比、五个原补充状态及 R1 七个状态共 48 张实拍，采图前后的完整 HTML 逐字节相等。产品每个场景的首卡边距为左 24 px、上 24 px，正文和表格横向溢出为 0，主蓝动作 0–1，表头与操作列不折行。正常流程逐态零错误，原主流程的每尺寸两条预期 409 在独立浏览器上下文留存。R2 的冲突采集使用独立 HTTP 客户端。

| 六态 | 1440×900 | 1280×800 |
| --- | --- | --- |
| 算法评测 | [原型](./browser/reference/01_algorithm_1440.png) · [产品](./browser/01_algorithm_1440.png) | [原型](./browser/reference/01_algorithm_1280.png) · [产品](./browser/01_algorithm_1280.png) |
| 积木评测 | [原型](./browser/reference/02_blocks_1440.png) · [产品](./browser/02_blocks_1440.png) | [原型](./browser/reference/02_blocks_1280.png) · [产品](./browser/02_blocks_1280.png) |
| 默认场景列表 | [原型](./browser/reference/03_scenes_1440.png) · [产品](./browser/03_scenes_1440.png) | [原型](./browser/reference/03_scenes_1280.png) · [产品](./browser/03_scenes_1280.png) |
| Step 3 阻断 | [原型](./browser/reference/04_blocked_1440.png) · [产品](./browser/04_blocked_1440.png) | [原型](./browser/reference/04_blocked_1280.png) · [产品](./browser/04_blocked_1280.png) |
| 签发快照 | [原型](./browser/reference/05_published_1440.png) · [产品](./browser/05_published_1440.png) | [原型](./browser/reference/05_published_1280.png) · [产品](./browser/05_published_1280.png) |
| 编译回执 | [原型](./browser/reference/06_bundle_1440.png) · [产品](./browser/06_bundle_1440.png) | [原型](./browser/reference/06_bundle_1280.png) · [产品](./browser/06_bundle_1280.png) |

两视图实发评测均为 200。数据集与场景身份独立，版本选择与实际双门禁通过原主流程重新证明。签发后的新场景仍回读六项精确资产和真实 M3.1/2 编译件。产品与原型的数据及布局差异沿用既有记录，本轮积木态新增一次真实评测提交与完成回执证据。R1 与 R2 的产品修复均只进行一轮。采集使用实际离线标签与工程锁，范围限于已登记样本和可复验的场景。独立复审由协调者接续。

[浏览器日志](./browser/browser.log) · [几何与错误](./browser/dom.json) · [主流程 HTTP 和 SQLite](./browser/http.json) · [原始 DOM](./browser/raw-dom.tar.gz) · [正常 HTTP 1440](./browser/normal-traffic-1440.json) · [正常 HTTP 1280](./browser/normal-traffic-1280.json) · [主流程拒绝 HTTP 1440](./browser/rejection-traffic-1440.json) · [主流程拒绝 HTTP 1280](./browser/rejection-traffic-1280.json) · [档案校验清单](./browser/SHA256SUMS)
