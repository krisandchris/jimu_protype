# FE-3 授权续验

固定产品 `52ff7b2d8e3da77b8a45d2460d1b4ed8f1eb7ead`，产品树 `0c37bc77329ad251eb7b64128150d7f59a6144eb`。只读原型 blob `efc95d936581eacd7cdc19d1c9d0b46ced9cfef8`。本轮只调整采集脚本与证据，复用该产品提交已通过的 L3 门禁。采集调整按 L1 核对差异与脚本，未执行全量回归（留待里程碑签收）。[原始门禁和输入](../gates.log)

## 原失败与本次授权

证据提交 `1221dae38da90f29ec5913535ba27a520ddc86cd` 原样保留。旧流程在 FE-2 基线依次遇到 Tailwind 工作目录、API 拦截范围和精确文本定位问题，三次进程退出 1。负责人通过新工单授权移出 FE-2 必经步骤，本轮直接对照产品和只读原型。 [初始失败](../attempt1/browser.log) · [第一轮](../attempt2/browser.log) · [停止位置](../browser.log)

| 授权后的节点 | 结果 |
| --- | --- |
| 初始采集 | 原型总览存在两个评测入口，同一选择器命中两处。退出 1，地点是参考态的首个导航。 |
| 原型选择器返工一轮 | 将导航限定为侧栏，并限定 Step 4 的实际继续按钮。原型与产品均完成两种尺寸下的六个主状态，退出 0。 |
| 补充原始 DOM | 在首个产品截图发现 Playwright 的默认光标隐藏策略给旧工作台隐藏 textarea 留下空 `style` 属性。两种尺寸出现同一采集差异。进程退出 1，测量值和可见内容保持一致。 |
| 原始 DOM 采集返工一轮 | 保持页面原有光标行为，取消截图时的动画样式干预。最终退出 0，34 张截图的采图前后原始 HTML 和几何完全一致。原型发布通知消失后采图。 |

[初始采集日志](./initial/browser.log) · [首轮成功日志](./round1/browser.log) · [原始 DOM 补采诊断](./raw-capture-initial/browser.log) · [最终日志](./final/browser.log)

## 逐态索引与实拍对照

每对链接依次为原型与产品。两种尺寸的候选首卡均为 `x=244, y=73`，左右栏接缝处的内容缩进和面包屑下方间距均是 24 CSS px。原型首卡也在 `(244, 73)`。原型保留自带侧栏、测试控件及其模拟数据，产品沿用 FE-1/FE-2 的导航和交互。

| 状态 | 1440×900 | 1280×800 | 实拍差异 |
| --- | --- | --- | --- |
| 算法评测 | [原型](./final/reference/01_algorithm_1440.png) · [产品](./final/01_algorithm_1440.png) | [原型](./final/reference/01_algorithm_1280.png) · [产品](./final/01_algorithm_1280.png) | 标题、切换和发起动作同卡。产品报告显示受评规则 v3、独立数据集引用、来源和范围。事实扰动样本的 P/R/F1 为 50%/50%/50%，Unknown 为 20%，原型使用模拟分值。 |
| 积木评测 | [原型](./final/reference/02_blocks_1440.png) · [产品](./final/02_blocks_1440.png) | [原型](./final/reference/02_blocks_1280.png) · [产品](./final/02_blocks_1280.png) | 原型按问项给模拟汇总。产品按精确问项与字段选择报告，右栏保留来源和抽检表。盲道字段有两个实测配对，P 50%、R 100%，右车为 FP。 |
| 默认场景列表 | [原型](./final/reference/03_scenes_1440.png) · [产品](./final/03_scenes_1440.png) | [原型](./final/reference/03_scenes_1280.png) · [产品](./final/03_scenes_1280.png) | 两者均先打开列表。原型预置阻断草稿及发布例，产品两行来自隔离库的已签发快照。新场景在会话中开始。 |
| Step 3 阻断 | [原型](./final/reference/04_blocked_1440.png) · [产品](./final/04_blocked_1440.png) | [原型](./final/reference/04_blocked_1280.png) · [产品](./final/04_blocked_1280.png) | 原型默认展开引用影响，模拟效果门禁通过。产品默认只显示一张根因卡和两个真实阻断态，展开后可追踪原始五条路径。 |
| 已签发快照 | [原型](./final/reference/05_published_1440.png) · [产品](./final/05_published_1440.png) | [原型](./final/reference/05_published_1280.png) · [产品](./final/05_published_1280.png) | 原型显示规则选集和上线占位。产品显示已锁定且尚未编译的快照、六项精确资产和审核入口。 |
| 编译回执 | [原型](./final/reference/06_bundle_1440.png) · [产品](./final/06_bundle_1440.png) | [原型](./final/reference/06_bundle_1280.png) · [产品](./final/06_bundle_1280.png) | 原型生成模拟名称和大小。产品展示真实 M3.1/2 CompiledBundle、包摘要、类别目录摘要与来源快照，可展开回读完整包。 |

附加候选状态按相同尺寸后缀命名。 `03b_versions` 记录一行内切换三版规则，`03c_manifest` 记录已选资产，`04b_paths` 记录展开的五条原始路径，`04c_effect_only` 记录完整引用而缺少报告的阻断，`04d_confirm` 记录双门禁通过后的第四步。

## 功能和归属

- 算法报告对 FP、FN、UNKNOWN 各筛出一条对应样本，随后「提交离线评测」向真实 API 发出 POST 并回显新回执时间和精确受评规则。积木来源是非机动车的原 N04 回包与独立真值，报告样本确定为右车。数据集各自拥有版本、摘要和自然名称，与新建场景「东门防护复核」及标识 `east_gate_review` 独立。
- 同一类别只有一行，实际切换 v2 时效果报告缺失，切换 v3 时现有报告未达标。清单去掉对应问项后，同一精确引用触发五条 `missing_reference`，默认一张卡，展开后核对全部路径。
- 把问项纳入后完整候选的请求原文保持相同。没有适用达标报告时，从独立浏览器上下文向真实写入口提交完整候选和断链候选，两者均返回 409。拒绝前后的 SQLite 发布行、引用索引和包文件投影完全相等。恢复适用报告后，用相同快照原文重新核证、签发与编译，刷新再进场景复核回执。
- 两尺寸的来源快照均为 `east_gate_review@1`，摘要 `sha256:4c5f5bac263efea15429cd64686845394a490a611e12b80ca8a7e22708d8efa5`。包摘要 `sha256:f47ad79461d5d1d6f8e575f32d1e70b8cbd0c706530865af8dc8d8114b15ab47`，类别目录摘要 `sha256:ab257a839f7833f273763114bb7b87de5dd0ae0efc38e6ef6f144474c396f756`。数据库增加一份发布和六条精确引用索引。包文件、首次回读与刷新回读一致。
- 每个候选主状态及附加状态的 `console.error`、`pageerror`、`requestfailed` 均为 0。每种尺寸的故意失败上下文保有两条原始 409 浏览器诊断。测试测得文档宽度等于视口宽度，主区与表格溢出均为 0，无外挂返回控件、原型测试开关和表头/操作列折行。每态实心蓝动作 0–1，评测数字为 `tabular-nums`。

[逐态几何和错误](./final/dom.json) · [功能断言及 SQLite 投影](./final/http.json) · [原始 DOM 归档](./final/raw-dom.tar.gz) · [正常 HTTP 1440](./final/normal-traffic-1440.json) · [正常 HTTP 1280](./final/normal-traffic-1280.json) · [故意失败 HTTP 1440](./final/rejection-traffic-1440.json) · [故意失败 HTTP 1280](./final/rejection-traffic-1280.json)

## 复跑

本次使用 Node 20.19.6、Playwright 1.60.0、Chromium 148.0.7778.96、Python 3.11.14、FastAPI 0.165.0、Pydantic 2.14.4。每种视口重新分配 Vite 和 FastAPI 回环端口、临时 SQLite、离线报告和临时输出。只读原型加载 Tailwind CDN 3.4.17 缓存文件，SHA-256 `176e894661aa9cdc9a5cba6c720044cbbf7b8bd80d1c9a142a7c24b1b6c50d15`。

```bash
node --check artifacts/fe3_review/review.mjs
FE3_PRODUCT=52ff7b2d8e3da77b8a45d2460d1b4ed8f1eb7ead \
FE3_PLAYWRIGHT=/home/hy/.npm/_npx/11e6a5b3df3e7c31/node_modules/playwright/cli.js \
FE3_TAILWIND_CDN=/tmp/fe1-tailwind-cdn.js \
FE3_OUT=/tmp/fe3-browser-review \
node artifacts/fe3_review/review.mjs
```

测量范围限于登记的离线配对数据。新场景使用已签发基础快照选择策略，编译依赖安装的工程锁。独立审查与测试交由协调者接续。
