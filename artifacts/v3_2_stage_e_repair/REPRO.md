# 阶段 E 返修重放

在返修产品树的仓库根执行。前端依赖和默认 Python `.venv` 须已安装。Chrome、Playwright 和 Tailwind 本地资源与阶段 E 原证据的要求一致。

```sh
export JIMU_PLAYWRIGHT=/absolute/playwright-project/package.json
export JIMU_CHROMIUM=/absolute/path/to/google-chrome
export JIMU_TAILWIND=/absolute/path/to/tailwind-3.4.17.js
export PYTHONPATH="$PWD/src:$PWD"
export JIMU_STAGE_E_API_PORT=25901 JIMU_STAGE_E_WEB_PORT=25902 JIMU_STAGE_E_PROTOTYPE_PORT=25903 JIMU_STAGE_E_SOURCE_PORT=25904
phase_work=$(mktemp -d)
bash artifacts/v3_2_stage_e/browser.sh "$phase_work"
.venv/bin/python artifacts/v3_2_stage_e/source_checks.py "$phase_work"
.venv/bin/python artifacts/v3_2_stage_e/verify_evidence.py "$phase_work"
.venv/bin/python artifacts/v3_2_stage_e_repair/probe.py "$phase_work"
bash artifacts/v3_2_stage_e/gates.sh
sha256sum -c artifacts/v3_2_stage_e_repair/SHA256SUMS
```

前四条验证命令生成 `browser/` 和 `repair/`。返修探针再复制 SQLite 与归档，故障 trigger、首次 CAS 空路径和 Chromium 派生修订均在副本处理。可通过 `JIMU_REPAIR_API_PORT` 与 `JIMU_REPAIR_WEB_PORT` 改用其他空闲回环端口。核对 `repair/http.json.gz`、`repair/storage.json` 和 `repair/browser-http.json.gz`，三个尺寸有精确版本、返回状态和回流截图。原始审查对照的关键文件复制至 `baseline/`，报告中的其余相对链接指向审查原目录的完整证据。

返修状态快照解包后可对精确创建的已部署场景执行只读回查。

```sh
.venv/bin/python -m jimu_host.execution_cli --archive /absolute/extracted/state/archive show --execution-id=stage-e-repair-managed-clean
```
