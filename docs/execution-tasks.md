# 运行态任务与持久归档

宿主以事项 6 已登记的 `deployment_digest` 提交单图。归档记录图像 SHA-256、图像引用、执行 ID、有效 N01 上下文、签发发布及部署身份。v4 默认 `subject`，可逐图指定 `rule_probability`。历史部署沿用固定模式，显式提供新上下文会触发正式入口的 `INVALID_TASK_CONTEXT`。

`--build` 可限定来源。宿主核对该构建有此部署的成功绑定，归档记录实际指定的构建及绑定。省略时，以本次准入读到的全部等效绑定作为可证明的关联范围。宿主从该范围的稳定首项读取同摘要 Bundle。执行重投沿用首次准入来源。首次指定来源后，可省略同一来源重投。为已登记执行追加或替换显式来源会返回 `EXECUTION_ID_CONFLICT`。

## 宿主入口

从仓库根目录运行，使用已安装的 `jimu` 包和运维方提供的安装工厂。

```bash
python -m jimu_host.execution_cli --archive "$EXECUTION_ARCHIVE" run \
  --ledger "$DEPLOYMENT_LEDGER" --deployment "$DEPLOYMENT_DIGEST" \
  --build "$BUILD_DIGEST" --execution-id "$EXECUTION_ID" \
  --image "$APPROVED_IMAGE" --image-ref "$IMAGE_REF" --n02-mode subject \
  --installer my_host:install

python -m jimu_host.execution_cli --archive "$EXECUTION_ARCHIVE" show \
  --execution-id "$EXECUTION_ID"

python -m jimu_host.execution_cli --archive "$EXECUTION_ARCHIVE" wire \
  --execution-id "$EXECUTION_ID" "$RESPONSE_DIGEST" > provider-response.bin
```

同一 Python 接口由 `jimu_host.execution_tasks.ExecutionTasks` 提供。`await tasks.run(ledger, installer, deployment_digest=..., execution_id=..., image=..., image_ref=..., context=N01TaskContext(n02_mode="subject"), build_digest=...)` 接收原始图像字节。`ledger` 可传登记库路径或已打开的 `DeploymentRegistry`。传路径时，仅在新任务准入或待执行任务需要绑定时打开登记库。`installer(bundle, physical_archive, image_input)` 返回管理已核验 `AdapterRegistry` 生命周期的同步上下文管理器。安装工厂负责现有模型实物和图像许可校验，正式 `run_image` 再按登记的精确 Bundle、策略和安装身份核验。命令 stdout 为正式结果 JSON。任务身份、宿主存储或使用错误输出结构化 stderr，退出码为 1。正式节点失败与质量拒收保留原协议的具名返回值。

`await tasks.show(execution_id)` 返回登记来源、当前状态、正式结果、节点调用、N02 观测、目标评分及命中、物理交换清单、AST 回执和内容。根据交换清单的请求或响应摘要，`await tasks.wire(execution_id, ref)` 读取原字节并复核摘要。引用必须出现在该执行的正式归档或交换记录内，并在该执行的物理库存在。每条操作记录须匹配已经登记的完整派发键。仅在原文响应信封携带同一完整派发键时，操作记录才能授权读取该原文。旧档案保留无法核实归属的原字节，公开视图隐藏该操作的原文地址。其他执行独有的引用和孤立 blob 均拒绝读取。档案根目录由本机文件系统权限管理，供被授权的宿主操作员使用。

## 中断和重投

SQLite 原子提交任务身份、开始派发的调用键、恢复材料和终态。进程间的本地文件锁按执行 ID 串行化申请、执行和恢复。本地模型、远端 Provider 与数据库分别提交，以下状态是宿主可以证明的交付边界。

| 状态 | 同文重投 |
| --- | --- |
| `completed` | 核对原图、终态和已发布的封条、回执、评分原文，返回原结果。无需打开部署登记库或启动安装工厂。 |
| `awaiting_dispatch` | 派发日志为空。完成原任务的首次实际执行。 |
| `delivery_pending` | 原封条、恢复快照和已确认回执在一次事务中提交。复用 `resume_delivery` 重验原始输入、Bundle 与回执。只处理待确认 AST，已写但确认丢失的 AST 按原摘要查回。模型、AST 求值及 N06 解析的新增次数均为零。 |
| `external_completion_unproven` | 已登记派发意图，但没有可以重建图级终态的封条或已保存结果。返回 `EXTERNAL_COMPLETION_UNPROVEN`，保留调用键、已收到的操作记录和原文。 |
| `hook_completion_unproven` | 有图级封条且已有终态 Hook 派发记录，整份终态尚未提交。返回 `HOOK_COMPLETION_UNPROVEN`，保留原调用证据。 |

从写入派发意图到调用 Provider 之间仍有进程退出窗口。看到派发意图只能证明该调用可能启动，单独的 Provider 原答也不足以重建完整图级终态。当前自动恢复边界是本地提交的完整终态或封条及恢复快照。执行 ID 冲突在安装、派发之前拒绝。该实现使用同一 Linux 本机文件系统上受控的 SQLite 与 `flock`。

## 已批准样图

既有口罩和停车启动命令可追加 `--execution-archive "$EXECUTION_ARCHIVE"`。启动器先核对批准的图片摘要和 N04 地址，重用原安装实物验证，再通过事项 6 登记此次签发构建和绑定，由公开 Python 入口提交实际部署及构建引用。安装输出目录保留 `binding.json`、`deployments.sqlite`、`bundle.json`、`image-result.json` 和原生调用日志。正式执行以独立 ID 提交，`show` 和 `wire` 可随后由无模型进程运行。

- [口罩样图与既有运行命令](../examples/m3_2_mask/README.md)
- [停车样图、实物目录和既有运行命令](../examples/m3_2_parking/README.md)
- [事项 6 部署登记](deployment-registry.md)

验收可用 `pytest -q tests/host/test_execution_tasks.py --basetemp <new-evidence-directory>`。受控停车用例使用独立进程和公开命令，保留 argv、stdout、stderr、SQLite、槽调用和内部求值计数。
