# 阶段 C 持久报告完整性复验

用 [inputs.txt](inputs.txt) 的固定产品树、两个独立复审输入目录及现有项目环境准备隔离副本。两个独立输入目录从磁盘读取，所有故障注入和业务写入均发生在本轮临时目录。

## 固定产品树

在临时目录创建 `candidate/`、`scripts/` 和 `browser/`，将仓库路径、产品提交的父提交和产品树写入临时目录内的 `repo-path`、`product-parent`、`product-tree`。用 `GIT_INDEX_FILE="$phase/gated-index" git read-tree "$tree"` 读取固定树，再执行 `GIT_INDEX_FILE="$phase/gated-index" git checkout-index --all --prefix="$phase/candidate/"`。链接项目默认 `.venv` 和 `frontend/node_modules`。将本证据目录的 [gates.sh](gates.sh) 复制到临时目录，执行 `bash "$phase/gates.sh" > "$phase/gates.log" 2>&1`。脚本会在生成 OpenAPI/TS 前后核对树字节。

## 真实 HTTP、宿主 CLI 和 Chromium

1. 将本目录的 `.py`、`.sh`、`.mjs` 脚本复制至 `"$phase/scripts/"`。用 `cd "$phase/candidate"` 切换后，执行 `JIMU_STAGE_C_STATE="$phase/state" PYTHONPATH="$PWD/src:$PWD" .venv/bin/python "$phase/scripts/seed.py"` 创建四页回归的受控状态。
2. 设置 `JIMU_ADMISSION_REVIEW` 指向前轮复审输入 `evidence/http-state`，设置 `JIMU_REPORT_REVIEW` 指向本轮故障的复审输入 `evidence/isolated`。具体位置见 [inputs.txt](inputs.txt)。宿主 CLI 用显式 `--library` 覆盖账本里指向原始复审库的路径。
3. 设置 `JIMU_PLAYWRIGHT`、`JIMU_CHROMIUM`、`JIMU_TAILWIND` 指向 Playwright `cli.js`、Chromium 可执行文件及 Tailwind 3.4.17。[依赖来源](../v3_2_stage_b/REPRO.md)
4. 执行 `bash "$phase/scripts/browser.sh" "$phase/candidate" "$phase/state" "$phase/browser" > "$phase/browser-run.log" 2>&1`。需要空闲回环端口 24061–24068，脚本只停止自己启动的进程。
5. [report_integrity_replay.py](report_integrity_replay.py) 按同一精确报告引用依次注入无法解码、结构无效和规范 JSON 内容与索引摘要不符。原签发锁字节及请求对象保留。脚本记录四库的文件和逻辑转储摘要、逐表行数、HTTP 请求及响应、宿主与控制面 CLI 状态码。结构无效用例内调用 [report_integrity_views.mjs](report_integrity_views.mjs) 取三种视口的报告列表、精确读回错误和核证诊断。最后恢复隔离库报告字节并验证再绑定、回执和锁。

[命令退出记录](browser-run.log) · [HTTP、CLI、SQLite](browser/report-integrity-http-cli-sqlite.json) · [报告与发布精确引用](browser/selected-report-refs.json) · [浏览器 DOM 和 HTTP](browser/report-integrity-ui.json)

回放脚本先在隔离副本上用原批准参数绑定一次，为旧工作台构建登记可核验来源。登记仅新增一条构建来源，重放须继续返回同一旧绑定回执。最初的回放把这一次登记也当作零写，随后对 CLI 字符串 `detail` 的外壳解析有误。保留两次脚本断言日志及实测 JSON，修正采证脚本后复跑损坏验证，产品树相同。[采证断言与退出日志](harness/)
