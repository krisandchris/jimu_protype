# 逐人口罩视觉测试

`synthetic_person_mask_visual@1` 是独立的测试发布。N02 用锁定的 Stage1 `person` 原生存在概率与校准阈值筛选，N03 按单个词项 `person` 定位。N04 对每个目标观察脸部可判性与口鼻覆盖。Rule 只依赖这两个观测字段，编译后 N05 模板为空。N06 使用相同人员框、该人的最终观测和独立无违规问项进行原生能力试验。受限理由仍处于试验阶段，正式返回保留 N06 失败与各目标 AST 回执。

| 登记样本 | 独立视觉参照 | 员工身份依据 |
| --- | --- | --- |
| `images/frame-a.png` | 一人，口鼻清晰裸露 | 历史合成相机名册登记一名虚构员工，可用本次的原图像素框独立核对 |
| `images/frame-b.png` | 左侧口罩完整覆盖口鼻，右侧背对镜头，脸部不可判 | 本次新增的合成对照图，两人均无名册 |

参考锚点和视觉答案存放在 `reference/visual_reference.json`，仅用于回读结果。启动器按 `reference/images.json` 的原始字节摘要放行两张 PNG。N04 接收原 PNG、同坐标标记 PNG 和当前问题，N06 接收本次图像与结果。部署独立核验 `reference/deployment.json` 中的 Master、Rule、Subject 和 `person` 标签。停车部署沿用自己的批准清单。

沿用停车示例的四个已安装模型节点、原生 Python 解释器和 N04 服务配置，从仓库根目录运行以下命令。两个图共享同一场景安装，各自有独立的执行 ID 和图级归档。

```bash
python -m examples.m3_2_mask.run_trial \
  --image examples/m3_2_mask/images/frame-a.png \
  --local-control examples/m3_2_mask/images/frame-b.png \
  --execution-id mask-visual-reviewed --output "$EVIDENCE_DIR/mask" \
  --stage1 "$STAGE1_DIR" --ground-source "$GROUND_SRC" \
  --ground-weights "$GROUND_WEIGHTS" --ground-base "$GROUND_BASE" \
  --ground-python "$GROUND_PYTHON" \
  --endpoint http://192.168.32.6:8029/v1/chat/completions
python -m examples.m3_2_mask.review_image \
  "$EVIDENCE_DIR/mask/image-result.json" "$EVIDENCE_DIR/mask/physical" \
  --historical-roster examples/m3_2_mask/reference/kitchen_roster.json
python -m examples.m3_2_mask.review_image \
  "$EVIDENCE_DIR/mask/control-931c2e527d66c584/image-result.json" \
  "$EVIDENCE_DIR/mask/physical"
```

`review_image` 按回执复算 AST 内容摘要并回读判断、字段、Trace 和目标身份。历史名册来自旧栈 `examples/live_inspection/scenes/trusted_scope.py`，捕获证据摘要见 `LIVE_THREE_TASKS_FIX/mask/synthetic-roster/intake.json`。副本保留原相机、设备、区域、原图摘要、尺寸、人工身份锚点及框。该单人样本须同时满足名册内容摘要、同图、同一 Subject、唯一目标、包含身份锚点和框 IoU ≥ 0.65。未提供名册、换图、对错目标或人数矛盾均返回适用性未定。比对只在推理完成后运行，当前图级契约没有逐人可信名册输入，归档里的正式类别是 `visible_mask_absence`。

井盖缺失尚缺 Stage1 的井口或井框主体路由，以及可锁定的井位和可见性输入。本次保持该类别未覆盖。

逐对象规则匹配部署沿用同一图像清单与发布规则，在运行命令追加 `--n06-protocol object-rule-match/v1`。每位获派人员的 `person_visible_no_mask` 原生分和命中集合进入图级 `objects`。两个图像分别派发；归档可用 `python -m examples.m3_2_parking.verify_object_matches "$RUN_DIR"` 离线复算。人员视觉观测与员工适用性仍按各自依据记录。
