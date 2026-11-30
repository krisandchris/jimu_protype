# FE-3 开发自验记录

产品代码与 L3 命令行门禁已完成。浏览器基线采集在两轮返工后仍失败，按工单停止。以下材料包含到停止位置的原始结果和后续复验入口。

产品提交 `52ff7b2d8e3da77b8a45d2460d1b4ed8f1eb7ead`，产品树 `0c37bc77329ad251eb7b64128150d7f59a6144eb`。FE-2 对照提交 `dcae133a`。只读原型 Git blob `efc95d936581eacd7cdc19d1c9d0b46ced9cfef8`。

## 评测和签发数据

- 算法评测使用仓库的 [口鼻可见性锚点](../../examples/m3_2_mask/reference/visual_reference.json) 和真实 WP-A1 试算。口鼻事实扰动集保留三份原锚点，增加两份明确注入错误观测的对照。失败报告以版本 3 执行，两次扰动产生 FP 和 FN，背向锚点产生 UNKNOWN。签发正例使用版本 1 在三份原锚点上的单独报告。两套输入的测量范围是算法对给定事实的判定。
- 积木评测使用 [独立读图标注](../../examples/m3_2_parking/reference/parking_observations.json) 和 [原 N04 回包](../../examples/m3_2_parking/physical_samples/n04_live_response.json)。单张图、两个目标各有两项布尔输出。原回包把右车轮落在盲道上报为 true，独立标注为 false，对应真实 FP。
- 局部离线材料用 [serve.py](./serve.py) 生成到每个视口独立的临时目录。样本数量、真值分母、P/R、Unknown、F1 和门槛均来自实际输入与服务端计算。报告与场景分别使用自己的 ID、版本、摘要和名称。评测提交只接收数据集与受评对象的精确引用，服务端对登记的配对样本重新评分。
- 新场景引用已签发的基础快照以选择排序、映射及提示词声明。后端沿资产库引用索引解析所选规则的精确资产。步骤 3 用冻结结构校验器检查完整性，并为每个选入的规则版本核证离线报告，包含已选入但暂未启用的类别。步骤 4 的写入口再运行相同的门禁。
- 编译由服务端读取精确签发快照后调用 `compile_bundle`。编译件按摘要原子写入 `<SQLite 文件名>.bundles`，精确回读复核快照引用及 Bundle 摘要。定向 API 测试以仓库 [口鼻工程锁](../../tests/host/deployment_inputs/mask.engineering.json) 驱动 M3.1/2 编译。浏览器脚本已配置同一工程锁。

## 可用范围

安装须配置已登记的 `JIMU_OFFLINE_EVIDENCE`。数据集说明和布尔问项样本分别由 `JIMU_EVALUATION_DATASETS` 与 `JIMU_BLOCK_EVIDENCE` 载入。编译使用 `JIMU_SCENE_ENGINEERING` 指向含 `compiler_version`、`engineering_manifest`、可选 `graph_settings` 的文件。未配置报告时相应视图显示空态，发布门禁阻断。新场景须有已签发的策略来源。向导草稿保留在当前场景页面会话，发布后由 SQLite 保存。小样本分数的用途限于记录中列明的离线范围。

## 命令行门禁

L3 由 FE-3 工单明确授权。API 类型使用主环境生成，Pydantic 2.14.4 与 2.7.0 分别运行五项门禁。

```sh
cd frontend
npm run generate:api
npm run check:api
npm run typecheck && npm run build && npm test
cd ..
bash artifacts/fe2_review/gates.sh "$PWD/.venv" /tmp/jimu-ui-api-py27
```

Python 驱动在每个环境依次执行 `ruff check src/ tests/`、`mypy --strict src/`、`pytest -q tests/architecture/test_layer_boundaries.py`、`pytest -q`、`python -m jimu.contracts.verify_schemas`。源树与退出码由驱动记录。

| 输入环境 | 结果 |
| --- | --- |
| Node 20.19.6、npm 10.8.2 | 类型检查、Vite 构建、9 项 Vitest 测试均退出 0 |
| Python 3.11.14，Pydantic 2.14.4，FastAPI 0.165.0 | 五项门禁均退出 0，层边界 59 项，全量 1040 项 |
| Python 3.11.14，Pydantic 2.7.0，FastAPI 0.115.14 | 五项门禁均退出 0，层边界 59 项，全量 1040 项 |

[命令摘要](./gates.log) · [完整压缩日志](./gates.full.log.gz) · [API 生成差异与摘要](./api-generation.log)

## 验收状态

| 验收项 | 初始状态与修正 | 已有证据与未完成项 |
| --- | --- | --- |
| 两类评测、数据集独立、抽检与新评测 | FE-2 只有试算与发布校验入口。新增评测页、双视图、固定版本引用和实际重算。 | 前端类型检查与构建通过。两尺寸的报告、筛选、提交与截图尚待浏览器验证。 |
| 默认场景列表、四步向导与版本选择 | FE-2 无场景列表。新增已签发快照列表和暂存草稿。初次类型检查发现只按生命周期过滤时不能推断规则类型，已用类型收窄修复。 | 定向 API 测试验证候选签发边界。页面版本选择、面包屑与各步骤截图尚待浏览器验证。 |
| 断链五条聚合为一根因、未达标不签发 | 新写入口重复核证并保留原始结构诊断。界面按问题代码与完整引用聚合，默认折叠。 | 定向 API 测试验证原始五条同引用、两类拒绝、无新增发布行，以及停用但选入规则也需要报告。界面折叠与展开、浏览器 409 分列及完整持久化证据尚待采集。 |
| 合法签发、编译及精确回读 | 新场景对每次提交重新核证。采用现有不可变发布、编译及按摘要回读。 | 定向 API 测试验证同一候选在补入报告后成功签发，回读快照与 Bundle 相同，重复编译回执相同。浏览器签发及编译回读截图尚待验证。 |
| 双视口与前后 DOM | 初次启动时对照工作目录未找到 Tailwind 配置，出现 `bg-canvas` 缺失。第一轮修复配置路径后，基线 API 拦截通配符误匹配 `/src/api/workbench.ts`。第二轮限制到 `/api/v1/` 后，基线主导航已渲染、能力目录 HTTP 200，精确文本定位仍失败。 | 三次浏览器进程均自行退出 1。最后位置是 1440×900 基线 `getByText('逐人口鼻覆盖观测', { exact: true })`。当次已记录的基线诊断数组为空。基线截图、只读原型逐态实拍、FE-3 两尺寸截图、布局与错误计数尚待验证。 |

[首次原始日志](./attempt1/browser.log) · [第一轮原始日志](./attempt2/browser.log) · [第二轮原始日志](./browser.log) · [到停止位置的 DOM 诊断](./dom.json) · [HTTP 归档](./http.json)

本次暂无可签收截图。截图索引预留算法评测 `01_algorithm`、积木评测 `02_blocks`、场景列表 `03_scenes`、双门禁阻断 `04_blocked`、签发快照 `05_published`、编译回执 `06_bundle`，尺寸后缀分别为 `1440` 和 `1280`。原型的模拟指标、场景名称和回执与上述仓库证据不同。逐态实际视觉对照待补。

后续可在获得继续授权后，把基线等待条件改为在「资产目录」内等待真实资产行。FE-2 把资产名称和生命周期徽标放在同一个文本容器，整段文本与原精确匹配表达式不同。保留最后一次 HTTP 200 记录，再重跑下方命令。

## 浏览器重跑

```sh
FE3_PRODUCT=52ff7b2d8e3da77b8a45d2460d1b4ed8f1eb7ead \
FE3_PLAYWRIGHT=/home/hy/.npm/_npx/11e6a5b3df3e7c31/node_modules/playwright/cli.js \
FE3_TAILWIND_CDN=/tmp/fe1-tailwind-cdn.js \
FE3_OUT=artifacts/fe3_review \
node artifacts/fe3_review/review.mjs
```

亦可将 Playwright 1.60.0 CLI 的绝对路径和已安装的 Chromium 作为输入。原型使用 Tailwind CDN 3.4.17，缓存文件 SHA-256 为 `176e894661aa9cdc9a5cba6c720044cbbf7b8bd80d1c9a142a7c24b1b6c50d15`。脚本在基线采集成功后将加载原型 HTML，并通过真实点击进入各态。脚本从 Git 导出 FE-2 前端、启动单独的 Vite、FastAPI、SQLite，结束后清理临时服务和数据库。

## 产品变更路径

- `frontend/src/validation/{Evaluation.tsx,Scenes.tsx,validation.css}`
- `frontend/src/{GateResult.tsx,Shell.tsx,components.tsx}`
- `frontend/src/api/{schema.d.ts,workbench.ts}` 与 `frontend/openapi.json`
- `src/jimu/api/{app.py,evaluations.py,scenes.py,workbench.py}`
- `tests/api/test_workbench.py`
