# 阶段 C 复验

[inputs.txt](inputs.txt) 记录产品提交、源树与参照摘要。浏览器和门禁使用同一精确产品树。证据中的样本 ID、标签、观测与宿主配置来自隔离的测试登记。

## 固定树门禁

1. 创建临时目录。将 [gates.sh](gates.sh) 放在目录根部，导出产品树到 `candidate/`，并链接仓库默认环境 `.venv` 和锁定的前端 `node_modules`。
2. 在临时目录的 `repo-path`、`product-parent`、`product-tree` 记录原仓库绝对路径、父提交和产品树。执行 `GIT_INDEX_FILE=<临时目录>/gated-index git read-tree <产品树>`。
3. 执行 `bash gates.sh > gates.log 2>&1`。脚本核对生成 OpenAPI/TS 前后的候选树字节，记录每条命令的退出码。适用 AGENTS §6.4 的测试中断熔断。

## 浏览器和真实 API

1. 在 `candidate/` 执行 `JIMU_STAGE_C_STATE=<临时目录>/state PYTHONPATH=src:. .venv/bin/python <证据目录>/seed.py`。每次复验创建新的种子目录。
2. 设置 `JIMU_PLAYWRIGHT`、`JIMU_CHROMIUM`、`JIMU_TAILWIND` 分别指向 Playwright 的 `cli.js`、Chromium 可执行文件、锁定的 Tailwind 3.4.17 静态文件。脚本仅为原型提供该静态依赖，产品请求由真实 FastAPI 处理。
3. 执行 `bash <证据目录>/browser.sh <candidate> <state> <output> > browser-run.log 2>&1`，其中 `output` 的父目录已存在。脚本使用回环端口 24061–24065，分别启动配置和未登记数据的 FastAPI/Vite 及静态原型服务。
4. 浏览器通过受控数据走算法结果、积木结果、发起评测、数据管理和既有发布双门禁。核对 `browser/<视口>/browser.json`、`browser/browser-scene-http.json` 和 `browser/publication-http.json`。
5. 脚本关闭配置态 FastAPI、移走当前规则标签文件并用同一 SQLite 状态重启。比较 `browser/before-restart.json`、`browser/restart-http.json` 和 `browser/api-processes.json`。重启轮检查精确报告读回、旧签发与安装锁、Bundle 摘要和同一安装请求重放。

[阶段 B 静态原型依赖来源与摘要](../v3_2_stage_b/REPRO.md)
