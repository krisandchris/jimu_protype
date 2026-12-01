# 阶段 A 修订复验

浏览器对照使用两个 Vite 实例，分别从 `d11540c` 与最终待提交树导出。两者代理到同一隔离 FastAPI，使用原 HOLD 受控目录的独立复制品。目录包含三个已签发算法、口罩规则三版和已有部署点位。FastAPI 通过真实 SQLite/API 提供数据。复验不发业务写入请求。

1. 在工作目录之外创建临时目录。将原独立 Review 的 `configured/` 复制为 `state/`。按 [输入清单](inputs.txt) 核对配置数据库与用于缺行测试的已签发旧目录。
2. 从仓库根目录运行 `bash artifacts/v3_2_stage_a_repair/start-api.sh "$local_state"`。该脚本为本地 FastAPI 提供环境配置，端口 23941。两个临时前端各自提供锁定的前端依赖，将 Vite 配置的代理端口设为 23941。分别运行 `npm run dev -- --host 127.0.0.1 --port 23943 --strictPort` 和 `npm run dev -- --host 127.0.0.1 --port 23944 --strictPort`。
3. 将 [recheck.mjs](browser/recheck.mjs) 复制到单独的可写证据目录。设置 `JIMU_PLAYWRIGHT` 为 Playwright 1.60.0 的 `cli.js`，`JIMU_CHROMIUM` 为 Chromium r1223 可执行程序。运行 `node recheck.mjs`。
4. 缺行反例用三个环境变量启用。将配置数据库 `state/library.sqlite` 复制为独立的 `library-configured.sqlite`，将原 Review 的 `missing/jimu/workbench-local/capabilities.sqlite` 复制为 `library-reduced.sqlite`。分别将两个复制品路径设置为 `JIMU_CONFIGURED_LIBRARY` 和 `JIMU_REDUCED_LIBRARY`，并将正在服务的隔离副本 `state/library.sqlite` 设置为 `JIMU_REPLAY_LIBRARY`。脚本在详情已打开时替换隔离副本，返回时由真实 API 读取旧目录，结束后恢复配置来源。源材料只读操作。
5. 使用 `sha256sum -c SHA256SUMS` 核对本轮存档。原 HOLD 报告在 `/tmp/jimu-stage-a-review.QjeX1A/evidence/REPORT.md`。

[门禁脚本](gates.sh) 记录 L3 实际命令。将待提交树导出到脚本目录的 `candidate/`，链接默认主环境 `.venv` 与前端锁定依赖，写入 `repo-path`、`product-parent` 和 `product-tree` 三个单行文件，并以候选树初始化独立的 `gated-index`。运行 `bash gates.sh`。原始日志包含逐命令开始、退出码和字节核验。
