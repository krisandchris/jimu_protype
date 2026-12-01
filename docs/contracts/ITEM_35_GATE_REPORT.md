# 事项 35 候选门禁报告

## 级别与候选

L2。差异包含共享声明、图配置、N04 和 N06 证据契约、Schema 导出及层间调用。本地分支为 `item-35-coordinate-n04`，基线为 `06de578491cb6368b58b8ccf26f10b33044d3164`，实现提交为 `ba019da4e9e93dc47ddac6c2f3fe29cce0e7993f`。主环境使用 Pydantic 2.14.4。2.7.0 兼容检查覆盖模型、编译和相关定向入口。

D03 §6.3G 的分片冲突已由用户批准给显式新版。旧 N04 继续使用原协议，旧双图物理 v1/v2 回放均已跑通。新协议选用独立 N04 slot 和工程配置，旧问项摘要保留，口罩和停车用 `coordinate-1` 精确新版本映射。[协议与安装说明](N04_COORDINATE_SHARDS_V1.md)

## 变更文件

以下组内文件名均相对于该组路径。可用 `git diff --name-only 06de5784..ba019da4` 核对 54 个实现文件。

| 路径 | 文件 |
| --- | --- |
| `docs/contracts/` | `INDEX.md`、`N04_COORDINATE_SHARDS_V1.md`、`ITEM_35_GATE_REPORT.md` |
| `examples/` | `n04_coordinate.py` |
| `frontend/` | `openapi.json`、`src/api/schema.d.ts`、`src/api/workbench.ts`、`src/validation/ScenePipeline.tsx` |
| `frontend/src/capabilities/` | `Center.test.tsx`、`Center.tsx`、`CreateQuestion.tsx`、`Detail.tsx`、`EnumValueChips.tsx`、`ModelSnippetPreview.tsx`、`SingleAnswerQuestion.tsx` |
| `src/jimu/api/` | `capabilities.py`、`prompt_previews.py` |
| `src/jimu/compiler/` | `bundle_compiler.py`、`n04_planner.py` |
| `src/jimu/contracts/` | `__init__.py`、`_bundle_values.py`、`adapter_io.py`、`bundle.py`、`compiled_plans.py`、`evaluation.py`、`execution_archive.py`、`graph_engineering.py`、`object_matching.py`、`observation_execution.py`、`observation_question.py`、`observation_shards.py`、`verify_schemas.py`、`wp_a1_ast.py`、`wp_a1_trace.py`、`wp_a2_runtime.py`、`wp_a2_validation.py`、`wp_a3_evidence.py` |
| `src/jimu/control_plane/` | `assets.py`、`library.py`、`validation.py` |
| `src/jimu/runtime/` | `ast_engine/facts.py`、`bundle_adjudication.py`、`dispatch.py`、`judgment.py`、`n06_ranking.py`、`object_matching.py`、`observation_executor.py`、`observation_shards.py`、`orchestrator.py`、`target_adjudication.py` |
| `src/jimu_host/` | `coordinate_observation.py` |
| `tests/` | `api/test_capabilities.py`、`contracts/test_wp_a1_contracts.py`、`host/test_coordinate_observation.py`、`runtime/test_coordinate_observation_wire.py` |

## 实际命令及结果

静态、边界和 Schema 门禁均退出 0。Ruff 在候选的 41 个 Python 变更文件通过，严格 mypy 检查 36 个源码文件通过，层边界 59 项通过。Schema 导出 240 个模型，并验证 17 对冻结夹具。冻结目录、冻结夹具、原型与历史取证的 Git 差异检查退出 0。

```bash
mapfile -t changed < <(git diff --name-only main..ba019da4 -- '*.py')
.venv/bin/ruff check "${changed[@]}"
mapfile -t sources < <(printf '%s\n' "${changed[@]}" | rg '^src/')
.venv/bin/mypy --strict "${sources[@]}"
.venv/bin/pytest -q tests/architecture/test_layer_boundaries.py
.venv/bin/python -m jimu.contracts.verify_schemas > /tmp/jimu35-browser.Z3hmrL/contracts.schemas.json
git diff --check main..ba019da4
git diff --exit-code main..ba019da4 -- docs/contracts/frozen docs/contracts/fixtures artifacts docs/ui/jimu_v3_2_workbench.html
```

主环境声明、编译与 API 组退出 0，共 389 项通过。开发期间的 Schema 清单曾遗漏新版集合，在增加独立清单和公开导出后通过。

```bash
.venv/bin/pytest -q \
  tests/contracts/test_bundle_contracts.py tests/contracts/test_graph_contracts.py \
  tests/contracts/test_golden_fixtures.py tests/contracts/test_wp_a1_contracts.py \
  tests/contracts/test_wp_a2_contracts.py tests/contracts/test_wp_a345_contracts.py \
  tests/control_plane/test_declarations.py tests/control_plane/test_hashing.py \
  tests/control_plane/test_validation.py tests/control_plane/test_asset_library.py \
  tests/compiler/test_rule_ast_compiler.py tests/compiler/test_bundle_compiler.py \
  tests/compiler/test_graph_bundle.py tests/api/test_capabilities.py \
  tests/api/test_release_validation.py tests/api/test_workbench.py
```

主环境运行和宿主组退出 0，共 386 项通过、1 项可选 XGrammar 检查跳过。该组覆盖历史双图回放、N04 原子归档、N06 比较路径和宿主任务执行。

```bash
.venv/bin/pytest -q \
  tests/runtime/test_coordinate_observation_wire.py tests/runtime/test_graph_observations.py \
  tests/runtime/test_graph_admission.py tests/runtime/test_graph_delivery.py \
  tests/runtime/test_graph_determinism.py tests/runtime/test_ast_evaluator.py \
  tests/runtime/test_wp_a1_ast.py tests/runtime/test_n06_ranking.py \
  tests/runtime/test_object_matching.py tests/runtime/test_compiled_bundle_closure.py \
  tests/host/test_coordinate_observation.py tests/host/test_parking_observation.py \
  tests/host/test_mask_visual.py tests/host/test_object_matching.py tests/host/test_execution_tasks.py

PYTHONPATH=src:/tmp/jimu35-grammar-test .venv/bin/pytest -q \
  tests/runtime/test_coordinate_observation_wire.py -k xgrammar

.venv/bin/pytest -q --basetemp /tmp/jimu35-browser.Z3hmrL/transport \
  tests/host/test_coordinate_observation.py -k 'real_http_shards or invalid_shard'
```

XGrammar 0.2.9 与 JSON Schema 2020-12 校验器独立确认了合法示例，以及缺项、多项、错索引、错题键、非法枚举和额外属性的拒绝。独立 CPU 依赖目录的专项退出 0，1 项通过。保留物理捕获的集成专项退出 0，3 项通过。

Pydantic 2.7.0 定向组退出 0，243 项通过、1 项可选 XGrammar 检查跳过。增加场景预览 HTTP 断言后的同入口单测退出 0，1 项通过。

```bash
/tmp/jimu-ui-api-py27/bin/pytest -q tests/contracts/ \
  tests/runtime/test_coordinate_observation_wire.py tests/host/test_coordinate_observation.py \
  tests/compiler/test_graph_bundle.py tests/api/test_capabilities.py
/tmp/jimu-ui-api-py27/bin/pytest -q tests/host/test_coordinate_observation.py -k real_http_shards
```

前端以下命令退出 0，Vitest 11 项通过。仓库当前没有独立 lint 或 E2E 脚本。浏览器通过 Orca 的隔离无头页执行，Vite 使用 18635，Uvicorn 使用 18636，SQLite 使用 `/tmp/jimu35-browser.Z3hmrL/catalog.sqlite`。两项开发服务已关闭。Web 表单采用 Modern Web Guidance 的原生表单、关联标签与提交错误提示。

```bash
cd frontend
npm run generate:api
npm run check:api
npm run typecheck
npm test -- src/capabilities/Center.test.tsx
npm run build -- --outDir /tmp/jimu35-browser.Z3hmrL/dist
```

浏览器用例以如下命令打开隔离页面。Vite 临时配置启用自动 JSX 转换并把 `/api` 转发至 18636。最初两种临时 React 插件加载方式出现 `vite/internal` 解析错误，换用临时配置后验收通过，仓库正式构建也通过。

```bash
JIMU_ASSET_DB=/tmp/jimu35-browser.Z3hmrL/catalog.sqlite .venv/bin/uvicorn \
  jimu.api.app:app --host 127.0.0.1 --port 18636
(cd frontend && ./node_modules/.bin/vite --config /tmp/jimu35-browser.Z3hmrL/vite.mjs)
orca tab create --headless --worktree current --url http://127.0.0.1:18635/ --json
```

## 观察记录

- 真实入口使用发布资产库、部署 SQLite、Bundle 构建和绑定，以实际 HTTP 发出带 Guided Schema 的单图请求。第一帧六目标、每目标两题，分片 `[1,2,3,4,5]` 与 `[6]`。第二片在第一片仍等待时返回。整帧提交 12 条 Fact，N06 一次消费全部 12 条。同坐标的两个目标按 ID 排序，跨帧复用短键时 Fact 和 Attempt 身份隔离。
- 两帧四份成功物理请求的 L1+L2 SHA-256 都为 `c51b6935c5b7c61f12b6be282e9d770751515e85204a62c5c8c17ef3a1e58d88`。每份只有一张原图。实际出站的两份动态 Schema 位置数量分别为 10 和 2。场景预览接口返回相同前缀及精确版本归属。受控抓包位于 `/tmp/jimu35-browser.Z3hmrL/transport`。
- 第二片回一项并在第二次修复为两项时，第一片仍只执行一次。连续两次漏项时，即使第一片成功返回十项，全帧仍零事实，并且 N06、AST 均不放行。分片失败保留原始回包和尝试身份。组框只下发一个并集框，GLOBAL 在首片使用 `i=0, box=null`；仅 GLOBAL 的帧调用一次，零任务帧不调用。
- Orca 浏览器在真实 API 上验证保留词错误、违规用语提示、创建后自动定位、编辑保存、更换摘要、刷新后按精确引用恢复和模型／平台详情切换。HTTP 创建、更新、目录和预览均返回 200。浏览器详情记录位于 `/tmp/jimu35-browser.Z3hmrL/browser-platform-detail.txt`。

## 未验证范围

取证使用环回 HTTP 接收器和 CPU XGrammar。线上 GPU 模型的观察质量、服务配置、缓存命中及延迟属于独立验收。现有人工实例和数据库保留，候选没有推送。协调者随后安排独立 Review 和 Test。

未执行全量回归（留待里程碑签收）
