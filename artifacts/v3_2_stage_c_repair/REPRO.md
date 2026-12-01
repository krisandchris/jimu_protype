# 阶段 C 返修复验

使用 [inputs.txt](inputs.txt) 记录的固定产品树和默认 Python 环境。此次复验使用隔离测试数据、真实 FastAPI/Vite/Chromium 和仓库宿主登记工厂。

## 门禁

在临时目录创建 `candidate/` 并导出固定产品树，链接仓库 `.venv` 和 `frontend/node_modules`。在临时目录根部写入 `repo-path`、`product-parent` 和 `product-tree`，分别对应仓库绝对路径、候选父提交和产品树。执行 `GIT_INDEX_FILE=<临时目录>/gated-index git read-tree <产品树>`，将 [gates.sh](gates.sh) 复制到该目录后执行 `bash gates.sh > gates.log 2>&1`。

脚本在 OpenAPI/TS 生成前后核对树字节，记录每个门禁命令的退出码。发生进程终止时遵照 AGENTS §6.4 熔断。

## 浏览器、CLI 和 SQLite

1. 在 `candidate/` 执行 `JIMU_STAGE_C_STATE=<临时目录>/state PYTHONPATH=src:. .venv/bin/python <证据目录>/seed.py`。每轮使用一个全新的 state。
2. 设置 `JIMU_PLAYWRIGHT`、`JIMU_CHROMIUM`、`JIMU_TAILWIND`，对应 Playwright 的 `cli.js`、Chromium 二进制和锁定的 Tailwind 3.4.17 文件。[依赖来源](../v3_2_stage_b/REPRO.md)
3. 执行 `bash <证据目录>/browser.sh <candidate> <state> <output> > browser-run.log 2>&1`。脚本使用回环端口 24061–24066，父目录需已存在。Repro 中的 CLI 子进程使用当前候选的 Python 模块和同一隔离 SQLite，不需要另行搭建数据库服务。
4. [browser.mjs](browser.mjs) 回放四页、门禁成功和拒绝。 [repair_http.py](repair_http.py) 核对并记录旧 API/CLI、初始化和安装的 HTTP 原文、SQLite 各表行数、逻辑转储及源文件摘要。[source_views.mjs](source_views.mjs) 分别移走 N04 和 Rule 源，在三个视口读取可用结果与目录。[restart.mjs](restart.mjs) 按精确引用比对重启前后的原报告、签发与安装锁。

旧库复验使用隔离种子库的备份，移除评测功能新增的表，保留原有资产、快照和引用索引。用真实 FastAPI 处理首个 GET，再用 CLI `initialize` 执行迁移，前后检查 SQLite 逻辑转储和物理文件摘要。
