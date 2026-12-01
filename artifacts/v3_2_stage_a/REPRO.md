# 阶段 A 浏览器复验

本轮浏览器从基线 `c3b2be72` 与已暂存产品树各自导出的前端启动两个 Vite 实例。两个实例代理到同一隔离 FastAPI。后端通过 `frontend/scripts/local-api.py` 导入仓库内已签发的停车、口罩场景。浏览器使用 Chromium 148.0.7778.96 与 Playwright 1.60.0，无请求拦截、模拟响应或写入业务资产。后端未配置现场部署和离线回执，页面以实际查询结果呈现缺失。

1. 将基线与产品分别检出或用 `git archive` 解压到两个目录，为两份前端安装锁定的依赖。在仓库根目录使用默认 Python 环境及临时状态目录执行 `env -u JIMU_ASSET_DB XDG_STATE_HOME="$stage_a_state" JIMU_DEV_PORT=23821 .venv/bin/python frontend/scripts/local-api.py`。从隔离环境启动，且无需设置任何评测或现场回流来源。
2. 将两个临时前端的 Vite 配置的 `/api` 代理目标改到 `http://127.0.0.1:23821`。基线运行 `npm run dev -- --port 23822 --strictPort`，产品运行 `npm run dev -- --port 23825 --strictPort`。也可自定义端口并提供 `JIMU_BEFORE` 和 `JIMU_AFTER`。
3. 将 [review.mjs](browser/review.mjs) 复制到新证据目录。设置 `JIMU_PLAYWRIGHT` 指向已安装 Playwright 的 `cli.js`，设置 `JIMU_CHROMIUM` 为 Chromium 可执行路径。执行 `node review.mjs`。脚本在同目录写入三种尺寸的截图、移动尺寸截图与 `results.json`。
4. 用 `sha256sum -c SHA256SUMS` 检查本轮存档。 [实际输入](inputs.txt) 和 [文件清单](product-files.tsv) 包含原型、OpenAPI、产品树及变更文件。

[门禁脚本](gates.sh) 记录本轮实际执行顺序。运行前将同一 Git 树导出到脚本目录的 `candidate/`，链接默认主环境 `.venv` 与前端锁定依赖，写入 `repo-path`、`product-parent` 和 `product-tree` 三个单行文件，并用该产品树初始化独立的 `gated-index`。门禁在持久会话执行，脚本逐项写出原始输出和实际退出码。Python 从候选目录加载源码，三次 `verify_bytes` 以同一 Git 树核对实际文件。
