# FE4-R2 第二轮返工

产品 `1a4d02954b1049510b5d98d14ecc54c3168ade34`，tree `43cd7554c6c56dcd37294e98d75c0bf37199829d`。基线 `57c054a5196bfe4a1a09c3d4d09dc3c1bb5a849c`。改动仅针对 FE4-R2。上一轮独立报告中 FE4-R1 为 APPROVE，FE4-R2 的 0444 阻断与原始证据保存在 [第二轮前 HOLD](previous-hold/INDEPENDENT-REVIEW.md)。

SQLite `BEGIN IMMEDIATE` 能在实际只读文件上取得事务。预检现在对策略主库执行用原值试写 `PRAGMA main.user_version`，随后回滚并继续校验现有策略记录。该路径使用服务实际打开的 SQLite 文件与账号权限，避免更改策略、点位、绑定或既有 `user_version`，也无需触发业务表的 INSERT。

定向回归提前确认了两种情况。UID 1000 下 0444 的既有库试写失败，可写后回滚与原文件逐字节一致。真实策略写入故障仍能保留绑定的精确原始回执，恢复后可重复补登记。

## 运行顺序与复跑

先在固定产品提交运行 `FE4_PARALLEL_ENVS=1 bash artifacts/fe4_r2_second/gates.sh`。前端命令按顺序执行。两套 Python 环境独立启动，每套环境内部的五项检查按顺序运行。脚本逐条打印实际命令和退出码。

门禁通过后，使用 `FE4_PRODUCT` 锁定本候选。`FE4_PLAYWRIGHT` 指向 Playwright 1.60.0 的 `cli.js`，`FE4_TAILWIND_CDN` 可指向 Tailwind CSS 3.4.17 本地副本。运行 `bash artifacts/fe4_r2_second/run-browser.sh`，先用既有 FE-4 正常 E2E 对照原型，再用本轮 `readonly.mjs` 启动两个视口各自独立的实际 Vite、公开 FastAPI 工厂和 SQLite。第二个脚本要求普通用户、Linux `strace` 和可用的 Chromium，`execve` 原件用于计算宿主 build / bind 调用增量。复跑时从证据提交取两份浏览器脚本，产品环境保持在本候选。

产品改动见 [文件清单](product-files.tsv)；旧 FE-4 和首轮返工证据不变。独立复审及终态 Test 由协调者串行派发。

## L3 门禁结果

两个环境报告的模块来自固定候选的工作树。完整逐条命令、开始/结束时间、版本及退出码见 [原始门禁日志](gates.log.gz) 和 [可读摘要](gates-summary.log)。本轮门禁脚本按第二轮产品差异核查格式，历史冻结原件不改动。

| 实际命令 | 退出码与结果 |
| --- | --- |
| `npm run generate:api` | 0 |
| `git diff --exit-code HEAD -- openapi.json src/api` | 0，API 产物零差异 |
| `npm run check:api` | 0 |
| `npm run typecheck` | 0 |
| `npm run build` | 0 |
| `npm test` | 0，9 项通过 |

| 实际命令 | Pydantic 2.14.4 退出码 | Pydantic 2.7.0 退出码 |
| --- | --- | --- |
| `ruff check src/ tests/` | 0 | 0 |
| `mypy --strict src/` | 0，118 个源文件 | 0，118 个源文件 |
| `pytest -q tests/architecture/test_layer_boundaries.py` | 0，59 通过 | 0，59 通过 |
| `pytest -q` | 0，1043 通过，372.58 秒 | 0，1043 通过，590.38 秒 |
| `python -m jimu.contracts.verify_schemas` | 0 | 0 |

定向 `pytest -q tests/api/test_fe4_operations.py` 退出 0，1 项通过。两套全量各有 1 条 Starlette `TestClient` 弃用警告。冻结契约、三组夹具、核心四层、宿主和原型差异为零，两份既有证据 SHA-256 清单分别校验通过。

## 双视口浏览器与持久层核对

| 实际命令 | 退出码 |
| --- | --- |
| `node artifacts/fe4_review/review.mjs` | 0 |
| `node artifacts/fe4_r2_second/readonly.mjs` | 0 |
| `python3 artifacts/fe4_r2_second/audit.py` | 0 |

原始 [浏览器命令记录](browser-commands.log) 与 [独立证据核对结果](audit.log) 分开保存。正常链路在两个视口均通过，控制台错误与页面异常均为 0。对照使用同一只读原型 Git blob `efc95d936581eacd7cdc19d1c9d0b46ced9cfef8`。故意的 0444 拒绝在两个视口各记录一条 HTTP 503 控制台诊断，页面异常为 0。

| 截图状态 | 1440×900 | 1280×800 |
| --- | --- | --- |
| 上一轮 0444 穿透 | [原 HOLD](previous-hold/1440x900/R2-read-only-policy-preflight-through.png) | [原 HOLD](previous-hold/1280x800/R2-read-only-policy-preflight-through.png) |
| 本轮 0444 绑定未启动 | [截图](readonly/1440x900/R2-readonly-blocked.png) | [截图](readonly/1280x800/R2-readonly-blocked.png) |
| 恢复可写后绑定及登记 | [截图](readonly/1440x900/R2-writable-bind.png) | [截图](readonly/1280x800/R2-writable-bind.png) |
| 可写预检通过后实际策略写失败 | [截图](readonly/1440x900/R2-bound-policy-failed.png) | [截图](readonly/1280x800/R2-bound-policy-failed.png) |
| 重载后按同一尝试补登记 | [截图](readonly/1440x900/R2-recovery-action.png) | [截图](readonly/1280x800/R2-recovery-action.png) |
| 补登记完成 | [截图](readonly/1440x900/R2-policy-recovered.png) | [截图](readonly/1280x800/R2-policy-recovered.png) |
| 正常部署与指定原型 | [产品](normal/1440x900/06-deployment-missing-source.png) · [原型](normal/1440x900/reference-deployment.png) | [产品](normal/1280x800/06-deployment-missing-source.png) · [原型](normal/1280x800/reference-deployment.png) |

在两套独立进程中，服务和策略文件所有者均为 UID 1000。将已有策略的 SQLite 设置为 0444 后，HTTP 返回 `policy_store_preflight_failed`，页面显示「绑定未启动」。进程跟踪中的 build、bind 增量各为 0，部署账本、策略库、点位库三个文件均与请求前逐字节一致。恢复 0644 后相同审批返回已绑定且策略已登记，两个宿主调用各增加一次，探测使用的 `user_version=23` 保留。

对第二份已发布快照，SQLite 的真实 INSERT 触发器在预检通过后拒绝策略写入，HTTP 保留 `registration_failed` 和新宿主回执。公开宿主 `get-attempt` 复读与 HTTP 回执一致。重载后按该已持久化尝试补登记，重复提交得到同一回执，宿主 build 和 bind 调用计数未变，三个原点位保持一致。

| 证据 | 1440×900 | 1280×800 |
| --- | --- | --- |
| HTTP 原件 | [HTTP](readonly/1440x900/http.json) | [HTTP](readonly/1280x800/http.json) |
| 宿主调用、独立回执 | [execve 跟踪](readonly/1440x900/host-execve.log) · [CLI 回执](readonly/1440x900/host-attempt-readback.json) | [execve 跟踪](readonly/1280x800/host-execve.log) · [CLI 回执](readonly/1280x800/host-attempt-readback.json) |
| 逐阶段 SQLite 记录汇总及数据库原件路径 | [汇总](readonly/1440x900/evidence.json) · [SQLite 原件](readonly/1440x900/sqlite) | [汇总](readonly/1280x800/evidence.json) · [SQLite 原件](readonly/1280x800/sqlite) |

截图同名 HTML 保存原始 DOM。每个视口的 SQLite 原件包括 0444 请求前、拒绝后、恢复可写后、实际写失败后和补登记后的三份数据库。证据可按 [SHA-256 索引](SHA256SUMS) 复核。
