# 阶段 D 竞态修订重放

在仓库主环境运行。原审查用例以原始字节压缩保存在 `review-original/`。执行副本只替换回环端口和 Playwright、Chromium 路径。基线前端从 `ca696c7be3d8f511536f7ab27db2ecdcea0a0805` 导出，三个模式均创建新的 SQLite 与 FastAPI 进程。

```sh
export JIMU_PLAYWRIGHT=/absolute/playwright-project/package.json
export JIMU_CHROMIUM=/absolute/path/to/google-chrome
export JIMU_TAILWIND=/absolute/path/to/tailwind-3.4.17.js
work=$(mktemp -d)
phase=artifacts/v3_2_stage_d_race_repair
bash "$phase/replay.sh" baseline "$work/baseline" 26091 26092
bash "$phase/replay.sh" repair "$work/repair" 26097 26098
.venv/bin/python "$phase/summarize.py" "$work/repair/run"
bash "$phase/replay.sh" review "$work/review" 26095 26096
bash artifacts/v3_2_stage_d/browser.sh "$work/prior"
bash artifacts/v3_2_stage_d/source_replay.sh "$work/prior"
bash artifacts/v3_2_stage_d/runtime.sh "$work/runtime"
bash artifacts/v3_2_stage_d/gates.sh
```

基线脚本退出 0 表示在隔离库复现了只签发一个类别的原缺陷。修复版脚本退出 0 表示三个指定视口分别证明拦截和唯一签发。受控停车标签具有独立数据集精确引用，报告由已有 API 计算。Playwright 只延迟已返回的真实候选和门禁响应。主库和已交付证据未参与写入。

完整门禁日志和大体积 HTTP 记录以 gzip 压缩保存，可用 `gzip -dc` 读取。测试进程被终止时按 AGENTS §6.4 熔断。
