# 阶段 C 统一准入第二轮复验

[inputs.txt](inputs.txt) 固定产品树、上轮独立复审核证来源与生成件摘要。复验使用隔离目录、真实 FastAPI/Vite/Chromium、受控宿主与 SQLite 副本。

## 固定树门禁

在临时目录导出固定产品树至 `candidate/`，链接默认 `.venv` 和 `frontend/node_modules`，写入 `repo-path`、`product-parent` 和 `product-tree`。执行 `GIT_INDEX_FILE=<临时目录>/gated-index git read-tree <产品树>`。将 [gates.sh](gates.sh) 复制到该目录并运行 `bash gates.sh > gates.log 2>&1`。脚本在 OpenAPI/TS 生成前后核对树字节并记录逐命令退出码。

## 真实入口和浏览器

1. 在 `candidate/` 用 `JIMU_STAGE_C_STATE=<临时目录>/state PYTHONPATH=src:. .venv/bin/python <证据目录>/seed.py` 创建全新受控状态。
2. 设置 `JIMU_ADMISSION_REVIEW` 指向独立复审的 `evidence/http-state`。脚本只从其中读取锁定输入并复制到本轮 state，结束时重新核对原文件摘要。
3. 设置 `JIMU_PLAYWRIGHT`、`JIMU_CHROMIUM` 和 `JIMU_TAILWIND`，分别指向 Playwright `cli.js`、Chromium 可执行文件和固定 Tailwind 3.4.17 文件。[依赖来源](../v3_2_stage_b/REPRO.md)
4. 执行 `bash <证据目录>/browser.sh <candidate> <state> <output> > browser-run.log 2>&1`。传入路径的父目录须已存在，使用回环端口 24061–24066。脚本依次运行已有四页及首轮修复用例、[独立库的宿主与存储复现](admission_replay.py)、[损坏锁界面](corrupt_gate.mjs)、双向来源隔离及重启。

`admission-http-cli-sqlite.json` 保存逐次命令、退出码、HTTP 响应、精确关联和 SQLite 表行数、逻辑转储及文件摘要。独立复审的合法旧安装由原宿主账本与策略库的评测快照共同核证。测试只对副本模拟锁损坏或替换，其 HTTP 等待及编译过程均使用固定候选。
