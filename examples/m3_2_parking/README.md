# 非机动车停放巡检

这个示例发布两条 OBJECT 规则。一个观测问题按目标采集车轮与盲道、白色停车线的位置关系。两条规则只依赖 N04，编译出的 N05 物理计划为空。示例使用已批准的测试图 `images/parking.png`（1536 × 1024，SHA-256 `a17325853ec562bbe1946769abd0074def1ab853adf603e58605dfed5f11f9be`）。该图为生成的巡检样图。[执行约定](../../docs/contracts/DECISIONS_M3_2.md)

## 安装与运行

宿主支持平台 Python 3.11。四个内核包均禁止导入 `jimu_host`。模型和栅格器各用自己的解释器，N04 通过 HTTP 调用已指定的 vLLM 服务。

| 节点 | 已实测入口及实物 | 验收边界 |
| --- | --- | --- |
| N02 | Stage1 的 `router.Router.route(fixed=False)`，受训 `attempt_1794067641121855970/best` 和 `trained/calibration.json` | 场景 v2 两个精确 Rule/Subject 选择器。合法低分、能力不足和故障分别记录。 |
| N03 | GroundAnything 原生 `infer.dlm.qwen3_openai_server`，BF16、SDPA、speculative、温度 0、4096 token | 保存完整 GAM 回包，按词项和整数网格投影。支持同图别名共指，不做 IoU 消重。 |
| N04 | vLLM 0.29.0，`Qwen3_5-9B`，公布根 `/Qwen/Qwen3.5-9B-AWQ`，上下文 16384 | 服务身份锁覆盖其公布信息。实际双 PNG、物理请求、HTTP 状态、finish_reason 和 inner content 可独立读取。 |
| N06 | 本机 `MSO1.system_one`，`models/base` 与 `models/adapter`，逐文件实物摘要 | 一次派发读本目标的槽位、几何和最终事实。受限理由处于能力验证阶段。 |
| N05 | M3.1 空工具计划 | 无工具 Adapter、工具运行和工具证据。 |

准备 Stage1 已训练模型、对应良好工作的 `router/.venv`，以及 GroundAnything 发布权重、原生代码提交 `7791c0e0cf0236191bd868df9551c856c9b1b8f7` 和发布者的 bundled Transformers `90dd8674248257e1115e531f2250fd85a32c3863`。GPU 实测环境为 RTX 4090，GroundAnything 使用 Python 3.12.12、Torch 2.9.1+cu128；Stage1 使用 Python 3.14.1、Torch 2.15.0+cu132、Transformers 5.22.1。栅格器需要可以导入 GI/librsvg、Cairo 和 Pillow 的宿主 Python。部署摘要覆盖实际字体文件、字形探针和 PNG 编码设置。

以下命令从仓库根目录执行。变量分别指向现有的 Stage1 根目录、GroundAnything 源码与权重、原生 Python、可写的本地缓存与新的归档目录。准备器在新目录中建立原生 base 视图，利用训练权重内的词表行数恢复 mask token，并逐字节暂存完整 DLM 文件。源码、权重源目录及冻结契约保持只读。

```bash
python examples/m3_2_parking/prepare_ground.py "$GAM_WEIGHTS" "$GAM_CACHE/base" --stage "$GAM_CACHE/checkpoint"
python -m examples.m3_2_parking.run_trial \
  --stage1 "$STAGE1" --ground-source "$GAM_SOURCE" --ground-base "$GAM_CACHE/base" \
  --ground-weights "$GAM_CACHE/checkpoint" --ground-python "$GAM_PYTHON" \
  --image examples/m3_2_parking/images/parking.png --output "$RUN_DIR" \
  --execution-id parking-review-01 --endpoint http://192.168.32.6:8029/v1/chat/completions
```

驱动调用发布快照校验、Bundle 编译、JSON 回读、部署绑定和 `run_image`。输出 `release.json`、`bundle.json`、`deployment.json`、`image-result.json`。如传入 `--local-control`，额外图片仅在本机验证前置节点，只有获准停车原图的摘要可发往 N04。每次运行使用新的输出目录。

`physical/blobs/<sha256>` 按原始字节保存逻辑请求、物理请求、原图、SVG、叠加 PNG、模型原答和 AST。图结果中每份回执的 `content_digest` 可定位原 AST；`physical/native/` 中的节点记录关联原始派发、回包及解释，`physical/dispatches/` 保存 HTTP 交互。`physical/encodings/` 关联逻辑摘要、双附件、物理请求摘要和计费字节数。

## 可复核样本

- `physical_samples/n02_*.json` 包含实际校准和 Stage1 对原图与空路面局部的真实回答。早期 N02 空路面样本为原图左下的 610 × 224 裁片，单独用于模型路由。正式整图 N01 最低分辨率为 320 × 240。
- `physical_samples/n03_parking.json` 保存真实 GAM 文本、解析结果和转换来源。基线中 bicycle、electric bicycle 各给出网格框 `[405,39,701,672]` 和 `[680,75,941,625]`。四行留下四个来源位置，`index_grounding` 发出两个索引，两条 Rule 共产生四次评估。
- `physical_samples/n04_live_response.json` 是原服务回应。首份正式双 PNG 请求长 8,807,548 字节，HTTP 200/stop。模型将两车的两个字段都报为 true，右车盲道回答与事前视觉记录的 false 冲突。先前直接发送 SVG 返回 HTTP 400，限制为一个输出 token 的测试返回 length 和原文 `{`。离线协议样本 `n04_offline_stop.json` 仅用于测试。[人工读图参考](reference/parking_observations.json)
- 首次联合 N06 请求包含四个类别命题、两个独立无违规命题和可弃权的证据、理由与错锚对照。t0 左车的场外/盲道/无违规原分依次为 0.3789/0.6831/0.5820，t1 右车为 0.3136/0.6520/0.4807。模型实际选择 observation/0、/1、/2、/3。四道理由均选 supports，两个错锚均选 none。模型的原生分类头经过通用温度校准，停车业务的分数校准仍待验证。[题本与物理请求摘要](physical_samples/n06_joint_questions.json) · [逐字原答](physical_samples/n06_joint_response.json)
- 首次四节点运行交付 `n06_failed/request_failed`、零条比较和两份完整 AST。早退、字段对账与 Comparator 的结构回归使用明确标记的离线输入。
- 一张通过 N01 的本地空路面裁片经真实 N02 得到零匹配，整图返回 Clean Frame。另一张含地面自行车图标的裁片通过初筛，真实 N03 返回一个候选。其他本地边界图上出现过 CUDA 显存不足和非法内存访问，已保留 N03 失败原包。N02 命中后 N03 返回零候选的分支通过离线整图回归，现场样本尚未复现这条路径。这些本地对照图均未发往 N04。

## 理由能力对照

在本机执行下列命令可读取锁定的测试图、额外两份 Stage1 留出集原图并生成原始请求与答复。每例采用相同的中立题干和正反选项顺序，分别测试独立图片、显式相反事实和证据不足。独立读图参考在派发前记录，视觉题不含参考答案。受控改变的事实只出现在实验问题中。留出图的原始像素保存在运行机器上。

```bash
python -m examples.m3_2_parking.probe_reasons --stage1 "$STAGE1" \
  --suite examples/m3_2_parking/reference/reason_controls.json --output "$CONTROL_DIR"
```

四例依次为原图左/右车的压盲道命题、两份不同街景的标线外命题。视觉参考依次为正、负、正、负，模型选择正、正、负、负。正反顺序的结果一致。四例给出未知观测时全部选正；原图两目标在中立题干中接受错锚。每项输出均可看到 valid、选项概率、abstain 和 confidence。实际选择和不确定性均保留在原答中。头部温度为 noul 0.9574、choice 0.9983、score 1.0642。[受控题本和图像身份](reference/reason_controls.json) · [48 份原答及模型实物摘要](reference/reason_trial_results.json)

对首次联合派发的 16 问和上述 48 问，分别用封存的物理输入和原图调用 Stage1 原生预处理。逐问比对的 token ID、选项 span、解码后的选项、图像网格和像素张量均一致。停车两目标在 Stage1 的 0–1000 网格中为 `[405,39,702,673]` 和 `[681,75,942,626]`，与 N03 原图浮点框换算及实际选项文本一致。Stage1 接收整张原图，区域选项编码为文本。该比对只运行预处理，沿用已归档的模型回答。[逐问输入核对](reference/native_input_audit.json) · [N06 安装实物](reference/n06_installation.json)

## GroundAnything 性能复测

在空闲的同一台 GPU 上分别以源权重目录、已暂存的权重目录作为 `--weights`。使用完全相同的原图、词项顺序、原生预处理和解码配置，每组新进程。计时覆盖同步后的模型调用、原生解析及原图坐标还原。首张、两次预热、十次稳定计时分别保存，p95 使用最近秩。

```bash
"$GAM_PYTHON" examples/m3_2_parking/benchmark_ground.py \
  --source "$GAM_SOURCE" --base "$GAM_CACHE/base" --weights "$GAM_WEIGHTS" \
  --image examples/m3_2_parking/images/parking.png --out "$BENCH_A"
"$GAM_PYTHON" examples/m3_2_parking/benchmark_ground.py \
  --source "$GAM_SOURCE" --base "$GAM_CACHE/base" --weights "$GAM_CACHE/checkpoint" \
  --image examples/m3_2_parking/images/parking.png --out "$BENCH_B"
```

| 权重位置 | 加载 s | 首张 s | 两次预热 s | 稳定 p50/p95 s | 图/s | 峰值 allocated/reserved 字节 | 原行/候选 |
| --- | ---: | ---: | --- | --- | ---: | --- | --- |
| 源盘 | 190.363 | 6.425 | 1.913 / 1.909 | 1.908 / 1.967 | 0.5220 | 11867953152 / 12096372736 | 4 / 2 |
| 暂存 NVMe | 15.258 | 6.587 | 1.936 / 1.931 | 1.910 / 1.942 | 0.5226 | 11867953152 / 12096372736 | 4 / 2 |

20 次稳定推理的原生文本逐字相同，全部整数框及原图浮点坐标相同，逐框 IoU 为 1。该样本的收益集中在权重已就位后的加载阶段。首次暂存的复制与摘要校验没有独立计时，未显式执行 fsync；每次加载前的 OS 页缓存未人为清空。该对照没有测得可推广的稳态吞吐提升。前期单 token RMS 融合实验 p50/p95 为 2.066/2.093 秒，直接载入 wrapper 的实验加载为 219.411 秒，两者均未采用。[全部原始延迟、模型设置和预测框](reference/ground_benchmark.json)

## 离线验证与回放

在同一台 RTX 4090 上复核三进程联合宿主时，源版本在停车图 N06 已结束、下一图 N02 返回的采样点仍为 N06 保留 6866 MiB。归还空闲 CUDA 缓存后，配对采样为 2286 MiB，整卡可用显存从 1621 增至 6309 MiB。三个模型仍在各自的进程中。历史六份 1920 × 1080 原包均在仅余 90.06–90.31 MiB 时申请 188 MiB 失败。两份小裁片报告 CUDA 非法地址，缺少定位首个出错内核的同步栈。

另选两张原生 1920 × 1080 普通停车图做本地定位。其中一张出现非法地址，失败原包保留，另一张在同锁新进程中返回两个候选。此后 1536 × 1024 原图再次得到四行、两个候选。该结果验证了样本级容量和跨图恢复，1080p 的普遍可用性仍待验证。原始 `four-live-01`、提交 `607f2873` 的离线回放及后续固定版本实跑均使用各自的归档和部署身份。

```bash
pytest -q tests/host/
python -m tests.host.parking_replay > parking-replay.json
python -m jimu_host.replay --source "$RUN_DIR/physical" --output "$REPLAY_DIR" \
  --dispatch "$RUN_DIR/physical/dispatches/$DISPATCH_ID"
```

最后一条命令按已封存的派发回读原始 N04 请求、附件和回答。重放产物记录来源为 replay。宿主定向测试还覆盖了 HTTP 400、length、回包身份不符、校准与 Rule 换版、第三条同主体规则、别名反序/量化碰撞及原生弃权。

### 核对 GroundAnything 的安装身份

部署清单是 [n03_load_manifest.json](reference/n03_load_manifest.json)。可以独立运行 `sha256sum` 比对该文件、原生 worker 及清单内两个目录的文件。base 的派生 `config.json` 为 `cca83ca2…`，checkpoint 原配置为 `22c369e2…`；派生基座张量为 `573ce5c3…`，完整 DLM 为 `3cf09355…`。启动器在加载及重启时逐文件核对，READY 通过实现版本引用进入 Bundle，并在物理归档中按摘要保存。阶段性能统计中的旧加载时间早于本次双目录完整性校验。CPU 生命周期反例可用 `pytest -q tests/host/test_ground_load_manifest.py` 独立运行。

## 对象级 N06 正式入口

在上述运行命令追加 `--n06-protocol object-rule-match/v1`，编译并绑定新版 N06 部署。默认的旧槽位继续支持历史试验。新版将全图获派的对象规则对作为一份本地 Stage1 请求，保留每对的原分和所有达到发布阈值的规则。每个对象的几何、最终观测、候选列表和 Rule 版本可从结果的 `archive.n06.task` 查回。逐对象结果位于顶层 `objects`。

`system_one.jsonl` 记录原生入口开始和返回时的原图摘要与逐对问项键。对完整的实调目录运行以下命令，可按原包重建物理请求、核对模型真实调用次数、重新计算匹配，并凭回执回读各目标 AST。该命令仅使用本地归档。

```bash
python -m examples.m3_2_parking.verify_object_matches "$RUN_DIR"
```
