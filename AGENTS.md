# jimu_protype 开发与验收（Codex Worker 规范）

## 1. 开工核验与两轨边界
- 动手前先读本文件、docs/contracts/INDEX.md 及相关冻结正文、DECISIONS；记录当前 worktree 路径、分支、HEAD 与目标 ref。
- **Track A（普通轨）**：单模块 Bug、文案/样式、局部重构与补测。直接实现最小 Diff、补回归测试并运行本地快检。
- **Track B（高危轨）**：涉及公共契约、状态流转、跨层依赖、难回滚变更，或**任何改变公共行为/错误语义的修改**（单文件同样适用）。先只读输出三行汇报（准备改哪里、哪条假设错了会改方案、用哪个反例验证），获确认后方可改码。
- **主动停机信号**：在开工或实现中一旦触及 Track B 边界、连续尝试无新证据、或发现需求与冻结规范冲突，**立即停止修改并输出 `STATUS: NEEDS_DECISION`**。
- **现场保留与防漏报**：停机时保持当前 worktree 原样，不自动 reset、不清理、不默认建 WIP 提交；交接附三行汇报、worktree 路径、HEAD、改动与未跟踪文件清单、最后一次有效测试证据。所有受阻、跳过、环境缺失或失败的命令必须原样回报命令与报错，严禁省略。

## 2. 契约与执行语义红线
- 冻结规范优先级：WP 细化优先于 D05 R2.2.2 与 D03 V1.1（D05 所引 D03 V1.2 在本仓映射到 V1.1）；发现冲突立刻停报。
- 分层边界：`src/jimu/contracts/` 只持共享类型；`control_plane/` 管声明、引用、生命周期与发布；`compiler/` 仅经公开发布接口编译；`runtime/` 只消费锁定 Bundle。核心层严禁反向依赖 `api/` 或 `src/jimu_host/`、跨层导入私有实现或回读控制面声明。
- 核心模型沿用 StrictModel、严格有限分数与显式 Schema；守住精确引用、规范化哈希、Category↔Rule 1:1、Impact Gate、规则签发、回放准入、build/bind 重验及 API 的 422/409/503 映射。
- 严格区分 N01 质量拒绝、N02/N03 技术失败、成功零命中与零评估；Clean Frame 保留短路原因。
- 守住 N04/N05 并行门禁、GLOBAL/TARGET 作用域与最终事实；坐标 N04 需匹配 N06 锁、分片独立重试、整帧原子提交。
- AST 保留 Kleene 三值与 Required Fail-Fast（UNKNOWN/NULL/NOT_APPLICABLE 为合法事实）；N06 按 score 降序、category_id 升序；Comparator 守住 P0–P7 主状态与指标生成条件。
- 交付重投仅用已封存结果，同键异摘要拒绝覆盖；外部完成未知时保护模型、工具与 Hook 幂等性。

## 3. 正式前端（`frontend/`）
- 正式代码位于 `frontend/`，只读视觉基准为 `docs/ui/jimu_v3_2_workbench.html`。API 改动须同步维护 OpenAPI、TypeScript 类型与客户端对账。
- 能力与六节点预览按执行器真实输入白名单投影并解析精确锁；严禁同名替代、直接展示控制面对象/AssetRef/接口原始响应，或为适配 UI 篡改物理请求。
- 默认 DOM 隐藏 `content_hash`、`sha256`、`asset_id`、`asset_type`、`version`、`lifecycle_status`、`metadata`、`subject_id`、`parent_subject_id`、`created_at`、`updated_at` 及审计 ID（出现任一默认露出即判定失败）；治理信息归「版本与影响」或默认折叠的「技术元数据」。
- N01–N06 预览须各自保留真实执行字段（N01 阈值与拦截、N02 触发与分流、N03 目标描述与检测短语、N04 问项/目标类型/Schema、N05 工具入参模板与生效配置、N06 表达式/排序/映射）。

## 4. 环境防串味与分级门禁
- **Worktree Python 导入校验**：在独立 worktree 执行任何 Python 命令前，先确认 `python -c "import jimu; print(jimu.__file__)"` 指向当前工作树下的 `src/jimu/`（必要时加 `PYTHONPATH="$PWD/src"`），严禁复用主目录 editable `.pth` 误测旧源码。
- **反作弊硬规**：严禁通过删除/弱化断言、新增 `# type: ignore` / `@ts-ignore` / `noqa` 或跳测来换取检查通过；遇到稳定复现的严重语义问题，当次补齐反例测试。
- **L1（每次改动必跑）**：Python 按改动路径跑 `ruff check <changed_paths>`、`mypy --strict <changed_src>`、`pytest -q <mapped_tests>`；前端在 `frontend/` 跑 `npm run typecheck` 与 `npm test -- <相关测试>`，接口改动加 `npm run check:api`；预览改动必跑 `npm test -- src/capabilities/PreviewIsolation.test.tsx src/validation/SceneNodePreviews.test.tsx`。
- **L2（契约/核心模型/跨层变动追加）**：`pytest -q tests/architecture/test_layer_boundaries.py` 与 `python -m jimu.contracts.verify_schemas`；涉及 ConfigDict/Validator/Schema 导出的版本敏感改动时，需在 Pydantic 2.7.0 环境跑 `pytest -q tests/contracts/`（若该环境不可用则原样报阻塞，不得静默跳过）。
- **L3（仅里程碑签收或明确要求时）**：串行执行全量 `ruff check src/ tests/`、`mypy --strict src/`、`pytest -q`、层界测试与 Schema 校验；遇超时/OOM 立刻停报，禁止拆分拼凑通过。L1/L2 交付需注明“未执行全量回归”。
- **交付实证**：汇报 ref、门禁级别、原始命令与退出结果、未验证范围，并严格区分浏览器、进程内 HTTP、模拟输入与物理推理证据。
