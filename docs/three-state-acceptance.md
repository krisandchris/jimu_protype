# 三态后端联验

从仓库根目录运行。环境需安装项目及开发依赖。每次传入一个尚不存在的输出目录。

```bash
python -m pip install -e '.[dev]'
evidence=$(mktemp -d)
python -m examples.three_state.verify --output "$evidence/result"
```

口罩使用批准的 `frame-a.png`，停车使用批准的 `parking.png`。离线联验从两个场景的样例声明生成 N02 v4 发布输入，将受控安装的工程配置和批准锁保存到文件，然后通过公开 CLI 创建资产库、部署登记库和执行归档。两场景各跑 `subject` 和 `rule_probability`。受控适配器提供确定性输入并计数，正式 Runtime 执行 N02 解析、计划、AST、N06 对账及归档。

| 用例 | 验收条件 |
| --- | --- |
| 两场景正常 | N01、N02、N03、N04、N06 各一次，N05 无调用。完整返回目标/规则对、每目标 AST、N06 原分和所有达到功能阈值的命中。 |
| 合法零派发 | 增强 N02 先得到主体，再将规则全部筛除。正式结果为 `succeeded / clean_frame`，N03–N06 零派发。 |
| 质量早退 | 正式结果为 `rejected`，只有 N01 调用。 |
| N03 故障 | 正式结果为 `failed / n03_failed`，保留已发生的 N01–N03 调用。 |
| 发布缺依赖 | 独立资产库省略一份精确 Question，发布报告 `missing_reference`，按同一发布锁导出报告 `missing_revision`。 |
| 中断恢复 | 进程在封条持久化后以 73 退出。新进程从 `delivery_pending` 进入 `completed`，封条不变，适配器、AST 求值和 N06 对账计数无新增。 |
| 历史回读 | 从执行反查精确部署、构建、Bundle 和发布。登记等效的第二个构建后原任务仍指向首次选择的构建。同文重投在登记库不可打开时返回归档结果。跨执行读取另一任务独有的 N06 原包得到 `WIRE_NOT_REFERENCED`。 |

`report.json` 汇总每个用例的预期、实测与通过状态。退出 0 表示所选矩阵通过，退出 1 表示至少一项失败。命令清单指向 `commands/` 中独立进程的参数、环境覆盖、预期和实际退出码、stdout 与 stderr。报告逐图包含实际 N02 物理路径、正式派发键、N04 末次事实与 N05 空记录、目标/规则对、AST 回执与正文、N06 发布策略和全量原分及命中。原件以 `wire` 输出的字节存档并核对 SHA-256。正式结果失败时，即使 CLI 退出 0，正常用例仍失败。

## 可选现场与实调原件回读

按两个场景既有 README 准备 Stage1 和 GroundAnything 安装。第一次将已批准安装导出为单独的声明、工程配置及批准锁目录。准备阶段进行实物校验和服务身份发现。保留这个目录可重复使用同一批输入。

```bash
python -m examples.three_state.native --output "$evidence/locked" \
  --stage1 "$STAGE1" --ground-source "$GAM_SOURCE" \
  --ground-base "$GAM_CACHE/base" --ground-weights "$GAM_CACHE/checkpoint" \
  --ground-python "$GAM_PYTHON"

python -m examples.three_state.verify --output "$evidence/live-and-controlled" \
  --native-inputs "$evidence/locked" --historical-mask "$ITEM7_MASK_ARCHIVE"
```

现场绑定和运行各自重新校验安装，与运维过程中的独立进程一致。现场 N04 使用既定服务 `192.168.32.6:8029`，图像摘要须属于已批准样图。现场报告标记 `live`，原服务回包随新执行归档。所选样本验证交付和回读，模型输出的 AST 与 N06 分歧原样保留。

场景输入文件缺失时，对应注册用例在 `report.json` 中记录 `scene`、`step: initialize_scene` 和 `error_path`。该场景跳过现场推理，其余用例继续，总退出码为 1。

`--historical-mask` 可单独使用，参数须指向事项 7 已封存的 `item7-mask-frame-a` 执行归档根目录。命令复制归档，再用公开 `show` 和 `wire` 回读历史实调原件。该组报告标记 `recorded_live_readback`，新增推理次数为 0。`controlled` 组的分数和计数来自受控输入。
