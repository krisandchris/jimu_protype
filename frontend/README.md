# JIMU 声明态工作台

工作台支持声明摘要、发布双门禁、规则试算、编译与部署、版本差异与引用影响查询。开发服务器将同源的 `/api` 请求转发至 `127.0.0.1:8000`。部署 `dist/` 时，将同源的 `/api/` 路径转发给 FastAPI，并为工作台页面路径回退到 `index.html`，以支持直接打开和刷新精确版本链接。

## 本地启动

在仓库根目录安装 Python 开发依赖并启动 API。仓库内的 OpenAPI 快照使用 Python 3.11、Pydantic 2.14.4 和 FastAPI 0.165.0 导出。

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]' 'pydantic==2.14.4' 'fastapi==0.165.0'
.venv/bin/python -m uvicorn --factory jimu_host.workbench_app:factory --host 127.0.0.1 --port 8000
```

在另一终端运行下列命令。Node.js 使用 20.19+ 或 22.12+。

```sh
cd frontend
npm ci
npm run generate:api
npm run typecheck
npm run build
npm run dev
```

打开 Vite 输出的地址。点击「校验快照」会提交当前编辑器的内容。内置示例来自 `examples.m3_2_mask.scene.mask_release()` 返回的声明快照。可以替换为通过资产库导出的其他快照。

## 边界与生成

- `src/jimu/api/app.py` 的 `POST /api/v1/releases/validate` 接收 `snapshot_json` 字符串，保留 JSON 原文，使控制面的重复键检查仍然生效。调用既有 `validate_declarative_snapshot(..., read_version=1)`，直接返回 `PublicationReadV1`。通过时包含快照，未通过时列出问题码、路径及原因。校验操作不写资产库，也不派发推理。
- `npm run generate:api` 从实际 FastAPI 应用导出 `frontend/openapi.json`，用 `openapi-typescript` 生成 `src/api/schema.d.ts`，再生成绑定这些路径、方法和响应类型的 `openapi-fetch` 客户端。组件直接使用生成类型。领域字段与 `structured_prompt` 均沿用后端契约。
- 生成脚本默认使用仓库的 `.venv/bin/python`，也可通过 `JIMU_PYTHON` 指定解释器。更新接口时一起提交 OpenAPI 与客户端产物。可用 `npm run check:api` 检查已存产物是否与当前导出环境一致。
- 视觉基准为 `docs/ui/jimu_v3_2_workbench.html`。配色、字族、阴影和侧栏尺寸取自该原型。React 交互独立实现，正式界面禁止引入原型单文件 JS 和「原型测试视角切换」。

## 上线时由宿主提供的输入

| 环境变量 | 用途 |
|---|---|
| `JIMU_ASSET_DB` | 已由声明资产库导入和发布的 SQLite 数据库。Diff 按类型、ID、版本、摘要精确查找新旧资产与真实引用。 |
| `JIMU_OFFLINE_EVIDENCE` | 操作方提供的 UTF-8 评测记录 JSON。每个启用规则修订对应一个数据集及其评测样本。 |
| `JIMU_REGISTRY_FACTORY` | 与部署 CLI 共用的受信 `module:factory`。宿主启动时加载实际安装的 `AdapterRegistry`；浏览器不能指定工厂。 |
| `JIMU_POLICY_DB` | 存放成功绑定的 Bundle、部署和 Unknown 策略回执的 SQLite 路径。回执按部署和策略共同寻址，可跨进程读取。 |

评测记录的顶层为 `{"runs":[...]}`。每条记录包括完整的 `rule_ref`、`dataset_ref`、0 到 1 的 `minimum_precision`、`minimum_recall` 及非空 `samples`。每个样本有唯一 `sample_id`，以及取值为 `true`、`false` 或 `unknown` 的 **字符串** `expected` 和 `observed`。前者来自标注，后者来自该版本的离线运行。服务端从逐样本记录重算精确率与召回率，同时记录数据集锁、两个门槛和证据摘要。参照不可判的样本排除；正例上的弃权计入漏检。分母为零、缺少该精确修订的评测、未达门槛均阻断出包。记录导入与评测数据的采集来源由宿主负责。

## 工作台操作

1. **发布校验**接收声明快照原始 JSON。结构门禁返回问题码、引用和路径；页面将同一未解析引用的各处错误归在一起。离线门禁独立展示。旧的 `/api/v1/releases/validate` 继续只做结构校验，正式编译和绑定会重新执行双门禁。
2. **资产摘要**接受单份声明，用控制面规范计算编辑后内容的摘要。**规则试算**使用快照中启用的完整 Rule 引用及同一编译上下文。布尔观察项可生成至多 243 行的完整真值表，单组试算可通过 `/rules/trials` 的 `inputs` 提交；最终事实面板支持带工具事实的通用 `/rules/evaluate`。每行返回真实 judgment、evidence 和 trace。口罩样例采用其已签发的脸部可判性保护表达式。
3. **编译与部署**输入已有的工程配置 JSON，字段为 `compiler_version`、`engineering_manifest` 和可选 `graph_settings`。成功时返回完整 `CompiledBundle`，运行态图部署使用 `M3.1/2`。绑定时以同一输入重建并核对预期摘要、策略锁与宿主真实安装。处置查询根据策略回执和规则判定返回人工复核、仅留痕或二次抓拍的路由意图，仅 `UNCERTAIN` 产生动作。实际队列投递和设备抓拍由消费该意图的业务系统执行。
4. **版本与影响**接受 `asset_type` 和 `before`、`after` 两个精确引用。结果包含下游、逐字段 AST 路径、完整声明 Diff 和按 JSON 路径展开的提示词逐行 Diff。检查切换需要提交候选快照；版本无法解析、候选未选择新锁、候选规则仍引用失效字段或受影响类别缺少显式重签的对应规则时阻断。修订下游并发布新场景可使用既有资产库流程。工作台的检查不会迁移历史引用。

API 的操作、请求及回执类型可在运行中的 `/docs` 查看。仓库中的口罩快照是声明示例，准确率与安装证明需由各自后端来源提供。

## FE-1 能力中心

本地联调可在 `frontend/` 的两个终端分别运行 `npm run dev:api` 和 `npm run dev`。未设置 `JIMU_ASSET_DB` 时，开发 API 在用户状态目录的 `jimu/workbench-local/capabilities.sqlite` 初始化仓库已有的停车和口罩发布；提供该变量时直接使用指定库。正式宿主继续使用上述 factory。样例两场景均为零工具，可在资产库导入 Tool 后按同一入口查看。

能力目录、草稿编辑、版本派生和生命周期操作经过 `/api/v1/capabilities`。服务端按编辑前完整声明检查并发冲突。版本号是调用方输入的不透明标识。发布受既有影响门禁保护，物理删除沿用资产库历史保留策略。算法图按类型、ID、版本和摘要解析每条依赖。运行 `npm test` 检查视图、引用核对、编辑和返回交互。

观察主体草稿可保存有序定位词。新词须符合锁定的定位协议，首尾空白、非 NFC 字符组合和协议保留标记会在保存时报到具体词项，词内空格和顺序原样保留。图编译要求工程 Grounding Profile 的完整主体引用及词序与声明一致。对未声明定位词的历史主体，详情仅读取 `JIMU_SCENE_ENGINEERING` 中完整引用匹配的图配置，显示原生词和配置摘要。新主体版本要用于定位时，需要部署方提供对应版本的工程配置。
