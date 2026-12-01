# 阶段 E SQLite 兼容修订重放

在返修产品树的仓库根运行。默认 Python 环境为 `.venv`。受控的审查留存输入已随证据打包，脚本复制输入后才运行。新库矩阵保留已签发资产和编译包，清空部署、策略和点位库，再为测试配置所需的空 SQLite。产品本身保持原日志模式。

```sh
export PYTHONPATH="$PWD/src:$PWD"
stage_e_wal=$(mktemp -d)
tar -xzf artifacts/v3_2_stage_e_wal/retained-input.tar.gz -C "$stage_e_wal"
JIMU_WAL_MATRIX_PORT=26011 .venv/bin/python artifacts/v3_2_stage_e_wal/matrix.py "$stage_e_wal/state" "$stage_e_wal/retained" retained
JIMU_WAL_MATRIX_PORT=26012 .venv/bin/python artifacts/v3_2_stage_e_wal/matrix.py "$stage_e_wal/state" "$stage_e_wal/fresh" fresh
JIMU_WAL_MATRIX_PORT=26013 .venv/bin/python artifacts/v3_2_stage_e_wal/matrix.py "$stage_e_wal/state" "$stage_e_wal/fresh-first" fresh-first
```

每个组合的 HTTP、SQLite 前后摘要、行哈希、宿主 CLI 及精确签发证明分别保存在输出目录，每条组合另有运行日志。矩阵按自有 PID 关闭隔离服务。

```sh
export JIMU_PLAYWRIGHT=/absolute/playwright-project/package.json
export JIMU_CHROMIUM=/absolute/path/to/google-chrome
export JIMU_TAILWIND=/absolute/path/to/tailwind-3.4.17.js
export JIMU_STAGE_E_API_PORT=26021 JIMU_STAGE_E_WEB_PORT=26022 JIMU_STAGE_E_PROTOTYPE_PORT=26023 JIMU_STAGE_E_SOURCE_PORT=26024
export JIMU_REPAIR_API_PORT=26025 JIMU_REPAIR_WEB_PORT=26026
browser_work=$(mktemp -d)
bash artifacts/v3_2_stage_e/browser.sh "$browser_work"
.venv/bin/python artifacts/v3_2_stage_e/source_checks.py "$browser_work"
.venv/bin/python artifacts/v3_2_stage_e/verify_evidence.py "$browser_work"
.venv/bin/python artifacts/v3_2_stage_e_repair/probe.py "$browser_work"
bash artifacts/v3_2_stage_e/gates.sh
```

发布后可用证据提交的 SHA 导出并核验完整清单。校验路径相对归档根。

```sh
export_dir=$(mktemp -d)
evidence_commit=$(git log -1 --format=%H -- artifacts/v3_2_stage_e_wal/SHA256SUMS)
git archive "$evidence_commit" artifacts/v3_2_stage_e_wal | tar -x -C "$export_dir"
(cd "$export_dir" && sha256sum -c artifacts/v3_2_stage_e_wal/SHA256SUMS)
```

前轮的独立复审定向 Pytest 已退出 143，按当时熔断结论保留，未重跑旧树。历史返修证据清单列入未提交的 `__pycache__`，本轮保持历史证据原样，新清单从 Git 暂存内容生成并从固定导出完整验证。
