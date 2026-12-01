# 事项 35 独立审查返修

## 级别、版本及变更

L2，因涉及共享事实、观察和归档契约，以及编译与运行的输入边界。返修起点 `09c1c65d4b098851f17dea038db4a783e7a41859`，实现 `600e2a8e9c13fe3907367b2eaea0645930068682`，本地分支 `item-35-coordinate-n04`。44 个返修文件的准确清单可用 `git diff --name-only 09c1c65..600e2a8` 查看，已另存为取证目录的 `changes.txt`。

- 冻结事实、证据和 Judgment 模型回归 `06de578` 实现。公开 AST 和 N06 入口对传入的模型实例重新校验。复用原审查脚本后，普通 `ResolvedFactRef` 和 `TargetJEVJudgment` 都拒绝其 GLOBAL 反例。额外回归用例绕过构造器送入 Comparator，实际结果为 P3 `JEV_FAILED`，无 Top-K 指标。
- 新版把 GLOBAL 事实放在独立归档记录中。授权从锁定的 Bundle、已绑定部署、计划和精确规则绑定复算。归档重读会拒绝缺失 Bundle 或擅改规则版本的内容。获授权规则的 AST 消费确定性的目标视图，整图事实只发布一次。对于同一目标上的旧 N06 共享证据池，仅发送所有相关规则共同授权的整图事实视图。已用同一题分别绑定全图与对象的真实图执行用例验证 AST 按规则隔离，N06 只收到授权交集。
- 新版单答案请求以至少一个可见 Unicode 字符为证据下限。纯 U+200B、零宽格式控制、组合标记、空白及空白填充均进入原有重试。中文、阿拉伯语、印地语和包含连写符的可见说明通过。
- 能力中心允许在列表中显式列入一次小写 `unknown`，同时要求至少一个可观察值。省略时由模型投影补一次。`unknown` 保留为运行状态，AST 的 `KNOWN` 值域只包含可观察值。模型片段和场景有效枚举使用同一投影。表单沿用 Modern Web Guidance 的关联标签和交互后错误反馈。[协议说明](N04_COORDINATE_SHARDS_V1.md)

## 隔离取证

源文件由 `git archive` 导出到 `/tmp/jimu35-repair.uxO3a0/final-checkout`。真实 HTTP 通过环回服务，发布与部署各用临时 SQLite。原审查脚本和原证据保持独立。

| 入口与回包 | 运行状态 | 分片尝试 | 最终 Fact | N06 | AST 回执 |
| --- | --- | --- | --- | --- | --- |
| 原审查单目标探针，两次 U+200B | `exhausted` | 2 | 0 | 0 | — |
| 公开 `ExecutionTasks` 六目标，第二片先返回 U+200B 后补可见多语说明 | `succeeded`、`evaluated` | 1 + 2 | 12 | 1 | 6 |
| 公开 `ExecutionTasks` 六目标，第一片成功且第二片两次 U+200B | `failed`、`n04_reconciliation_failed` | 1 + 2 | 0 | 0 | 0 |

两次公开任务均保存三份实际 HTTP 回执。原始 U+200B 通过 `ExecutionTasks.wire` 读回。原 `public_overlap.py` 对两帧的并发、超时和乱序重试依旧通过。原迁移探针对口罩和停车分别比对九种布尔与未知组合，输出日志逐项可核对。

Orca 隔离浏览器经 Vite 18783 转发至 Uvicorn 18784，使用独立 `browser.sqlite`。表单拒绝 `Unknown`，接受小写 `unknown`，创建、刷新和模型预览均走真实 API。实存声明和模型预览均显示 `["亮","unknown"]`，事实枚举只含 `亮`。另建精确新版问项发起实际 HTTP 请求，声明、L2 和 Guided Schema 均为 `["可判","unknown","不可判"]`，模型返回 `unknown` 后获得 `Fact.status=UNKNOWN`、`value=null`，N06 执行一次。

本机取证目录 `/tmp/jimu35-repair.uxO3a0`，主要文件包括 `frozen-review-probe.log`、`invisible-review-probe.log`、`public-repaired-final.log`、`public-overlap.log`、`explicit-unknown.log`、`browser-validation.txt`、`browser-explicit.txt` 和 `browser-stored.json`。受控传输档案路径已写入对应日志。

## 命令及结果

下列命令在所列隔离导出目录执行。主环境使用项目 `.venv/bin`，第二环境使用 `/tmp/jimu-ui-api-py27/bin/python`，日志保存在取证目录。

| 检查 | 结果 |
| --- | --- |
| `ruff check` 按返修差异选取 38 个 Python 文件 | 0 |
| `mypy --strict` 按返修差异选取 34 个源码文件 | 0 |
| `python -m jimu.contracts.verify_schemas` | 0，241 个 Schema、17 对冻结夹具 |
| 正常传输、边界、能力中心 API、历史回放定向组 | 0，157 通过、1 跳过 |
| Comparator、AST、N06、图交付与宿主执行任务组 | 0，341 通过 |
| 受影响声明、契约、编译、工作台 API 定向组 | 0，361 通过 |
| Pydantic 2.7.0 定向组 | 0，261 通过、1 跳过 |
| XGrammar 0.2.9 独立 CPU 检查 | 0，1 通过 |
| `npm run check:api`、`npm run typecheck`、`npm test -- src/capabilities/Center.test.tsx`、`npm run build -- --outDir /tmp/jimu35-repair.uxO3a0/dist` | 均为 0，Vitest 11 通过 |
| `git diff --check 09c1c65..600e2a8` 及冻结文档、夹具、历史取证和原型差异检查 | 均为 0 |

```bash
python -m pytest -q --basetemp ../transport-final \
  tests/runtime/test_coordinate_frozen_boundary.py tests/runtime/test_coordinate_observation_wire.py \
  tests/host/test_coordinate_observation.py tests/api/test_capabilities.py \
  tests/architecture/test_layer_boundaries.py tests/host/test_parking_observation.py \
  tests/host/test_mask_visual.py
python -m pytest -q \
  tests/runtime/test_comparator.py tests/runtime/test_graph_observations.py \
  tests/runtime/test_graph_admission.py tests/runtime/test_graph_delivery.py \
  tests/runtime/test_n06_ranking.py tests/runtime/test_ast_evaluator.py \
  tests/runtime/test_wp_a1_ast.py tests/runtime/test_object_matching.py \
  tests/host/test_execution_tasks.py
python -m pytest -q \
  tests/contracts/test_wp_a1_contracts.py tests/contracts/test_wp_a2_contracts.py \
  tests/contracts/test_wp_a345_contracts.py tests/contracts/test_graph_contracts.py \
  tests/contracts/test_bundle_contracts.py tests/contracts/test_golden_fixtures.py \
  tests/compiler/test_rule_ast_compiler.py tests/compiler/test_bundle_compiler.py \
  tests/compiler/test_graph_bundle.py tests/control_plane/test_declarations.py \
  tests/control_plane/test_validation.py tests/control_plane/test_hashing.py \
  tests/control_plane/test_asset_library.py tests/api/test_workbench.py
/tmp/jimu-ui-api-py27/bin/python -m pytest -q tests/contracts/ \
  tests/compiler/test_graph_bundle.py tests/runtime/test_coordinate_frozen_boundary.py \
  tests/runtime/test_coordinate_observation_wire.py tests/host/test_coordinate_observation.py \
  tests/api/test_capabilities.py
PYTHONPATH=src:.:/tmp/jimu35-grammar-test python -m pytest -q \
  tests/runtime/test_coordinate_observation_wire.py -k xgrammar
PYTHONPATH=src:. python /tmp/jimu35-review.9rLE8h/frozen_scope_probe.py
PYTHONPATH=src:. python /tmp/jimu35-review.9rLE8h/invisible_evidence.py
PYTHONPATH=src:. python /tmp/jimu35-review.9rLE8h/public_overlap.py
PYTHONPATH=src:. python /tmp/jimu35-review.9rLE8h/migration_probe.py
PYTHONPATH=src:. python ../public_repaired.py
PYTHONPATH=src:. python ../explicit_unknown.py
```

普通 Python 环境跳过可选的 XGrammar，随后在独立依赖目录实测通过。返修中间提交曾令旧测试钩子无法观测 AST/N06 调用，最终提交恢复原有普通目标入口后重新运行该组。

未在 GPU 模型服务上验证识别质量或线上缓存命中。未推送，现有人工实例、数据库和历史证据保持可用。待独立复审。

未执行全量回归（留待里程碑签收）
