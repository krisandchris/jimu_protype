# V3.2 阶段 B 复验

[输入及摘要](inputs.txt) 记录父提交、候选树、OpenAPI、原型、所用外部语法及浏览器版本。所有执行源均指向产品提交。隔离数据库是仓库测试材料，浏览器会创建三组新的草稿版本。

## 门禁

1. 用 `git archive <产品提交>` 导出到本证据目录旁的工作目录 `candidate/`，链接仓库默认主环境 `.venv` 和前端已锁定的 `node_modules`。
2. 将 [gates.sh](gates.sh) 放到 `candidate/` 的父目录。向该父目录的 `repo-path`、`product-parent`、`product-tree` 分别写原仓库绝对路径和输入中对应的两项摘要，用 `GIT_INDEX_FILE=<父目录>/gated-index git read-tree <产品树>` 初始化专用索引。
3. 执行 `bash gates.sh > gates.log 2>&1`。脚本记录每条命令和真实退出码，生成 API 后复核候选树文件字节。门禁只使用默认环境。

## 浏览器与 API

1. 将 [seed.py](seed.py) 和三个 `vite*.config.mjs` 放在临时目录。以仓库根目录运行 `JIMU_STATE=<临时目录>/state PYTHONPATH=src:. .venv/bin/python <临时目录>/seed.py`。种子为停车、口罩和通用 ToolPlan 测试快照。工程配置只启用停车版本精确 Profile 的查阅。
2. 用隔离环境设置 `PYTHONPATH=<仓库>/src:<仓库>`、`JIMU_ASSET_DB=<临时目录>/state/assets.sqlite`、`JIMU_SCENE_ENGINEERING=<临时目录>/state/engineering.json` 和 `JIMU_DEV_PORT=23861`，执行 `.venv/bin/python frontend/scripts/local-api.py`。在 `frontend/` 运行 `npm run dev -- --config <临时目录>/vite.config.mjs`。使用 `python3 -m http.server 23863 --bind 127.0.0.1 --directory docs/ui` 提供只读原型。
3. 浏览器脚本 [review.mjs](browser/review.mjs) 使用 Chromium 148 和 Playwright 1.60。设置 `JIMU_CHROMIUM`、`JIMU_PLAYWRIGHT` 为 Chromium 可执行文件和 Playwright 的 `cli.js`。设置 `JIMU_TAILWIND` 指向与输入摘要相同的 Tailwind CDN 3.4.17 文件。脚本只为原型路由这一静态依赖，产品请求全部由隔离后端真实处理。将脚本复制到可写的证据目录再运行 `node review.mjs`。重跑使用新种子数据库以避免覆盖已有测试草稿。
4. 额外使用空数据库启动 23865 端口的 API，并以 `vite-empty.config.mjs` 启动 23864 端口。分别不设置任何业务环境变量和数据源，以 `.venv/bin/uvicorn jimu_host.workbench_app:factory --factory --host 127.0.0.1 --port 23867` 和 `vite-unconfigured.config.mjs` 启动未配置后端与页面。执行 [edge.mjs](browser/edge.mjs) 核对空库、503、错误精确摘要、重复规则和窄屏 Escape 焦点。脚本共享第一轮成功生成的草稿 ID。

## 宿主请求

将 [capture.py](physical/capture.py) 复制到可写目录。下载锁定的 GroundAnything 语法文件并核对 [输入摘要](inputs.txt)。随后从产品仓库根目录执行 `PYTHONPATH=src:. .venv/bin/python <捕获脚本> <语法文件>`。请求来自实际 codec、适配器和归档，而浏览器使用的是声明和编排预览。N03 将真实序列化字节传入受控离线客户端。N04 走编译、图派发、双 PNG 栅格、请求渲染及离线响应，可读取归档关联和原始请求。两者使用合成图片和仓库内封存的答复样本。N05 的浏览器写读与影响门禁使用真实 API 和资产库。

- 锁定语法 [GroundAnything 7791c0e](https://raw.githubusercontent.com/groundingpi/GroundAnything/7791c0e0cf0236191bd868df9551c856c9b1b8f7/grounding_anything/protocol.py)
- 静态依赖 [Tailwind 3.4.17](https://cdn.tailwindcss.com/3.4.17)
