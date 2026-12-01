# 阶段 B N04 返修复验

## 物理线包

1. 单独导出修前 `feac98a` 与修后产品仓库文件，各自使用默认 `.venv`。将证据目录复制到可写临时路径。归档的 `hold/physical/independent.py` 提供相同三问项发布快照，其中两问项由 N02 激活。
2. 在修前和修后仓库各执行 `PYTHONPATH=src:. .venv/bin/python <证据>/physical/check.py project <证据>/original-archives/multi-1 before`，在修后改最后一个参数为 `after`。比较 `same-logical-*-identity.json` 的逻辑、目录及部署摘要，核对其新旧 V2 原文。
3. 在修后仓库执行 `PYTHONPATH=src:. .venv/bin/python <证据>/physical/check.py capture <独立审查>/physical`。独立审查的原路径载于 [inputs.txt](inputs.txt)，它提供原多问项 V1/V2 物理归档与请求。也可创建一个临时目录，从 `original-archives/` 复制 `multi-1`、`multi-2`，从 `hold/physical/` 复制 `multi-v1-wire.json` 和 `multi-v2-wire.json`，然后将该目录传给 `capture`。在同一仓库执行 `PYTHONPATH=src:. .venv/bin/python <证据>/physical/negative.py`，生成非法成员的正式失败记录。
4. 对两个历史版本，运行 `PYTHONPATH=src:. .venv/bin/python -m jimu_host.replay --source <证据>/original-archives/multi-<1或2> --output <新目录> --dispatch <source下dispatches中的原行文件>`。

## 浏览器和门禁

1. 按 [阶段 B 原复验](../v3_2_stage_b/REPRO.md) 准备全新种子和 Chromium。在种子目录添加来自原 HOLD 脚本的已签发审查数据。执行 `JIMU_ASSET_DB=<隔离数据库> PYTHONPATH=<证据>/hold/physical:src:. .venv/bin/python <证据>/browser/seed_review.py`。
2. 使用同一隔离后端配置，将 FastAPI 放在 23961，原型静态服务放在 23963。由 [Vite 配置](browser/vite.config.mjs) 代理 Web 和 API。与原复验采用相同的 Playwright、Chromium 及有摘要的 Tailwind 原型依赖。设置 `JIMU_PRODUCT=http://127.0.0.1:23962`、`JIMU_PROTOTYPE=http://127.0.0.1:23963/jimu_v3_2_workbench.html`，执行 `node n04.mjs`、`node full.mjs`。
3. 按原复验的候选树制作方法，用 [gates.sh](gates.sh) 在固定修后候选树运行完整阶段门禁。日志记录每一项退出码。
