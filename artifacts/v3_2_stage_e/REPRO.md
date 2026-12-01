# 阶段 E 重放

在阶段 E 产品提交的工作树执行，保留此目录中的重放脚本。使用默认 `.venv` 与已安装的前端依赖。Playwright 从所给 package.json 所在的 Node 项目加载，Chromium 由给定的可执行文件启动。原型的 Tailwind 3.4.17 Play CDN 资源从同版本本地文件提供。

```sh
export JIMU_PLAYWRIGHT=/absolute/playwright-project/package.json
export JIMU_CHROMIUM=/absolute/path/to/google-chrome
export JIMU_TAILWIND=/absolute/path/to/tailwind-3.4.17.js
stage_e_work=$(mktemp -d)
bash artifacts/v3_2_stage_e/browser.sh "$stage_e_work"
PYTHONPATH="$PWD/src:$PWD" .venv/bin/python artifacts/v3_2_stage_e/source_checks.py "$stage_e_work"
.venv/bin/python artifacts/v3_2_stage_e/verify_evidence.py "$stage_e_work"
```

脚本启动互相隔离的 FastAPI、Vite 和原型 HTTP 服务，默认仅监听回环地址 24901–24903。可用 `JIMU_STAGE_E_API_PORT`、`JIMU_STAGE_E_WEB_PORT`、`JIMU_STAGE_E_PROTOTYPE_PORT` 指定空闲端口。使用临时 SQLite 与归档，退出时关闭这些子进程和 Chromium。注册表工厂与运行答复由仓库已有受控适配器提供。阶段 C 的只读 seed 提供初始资产和离线标签，`controlled.py` 追加精确行政登记的公开规则修订、独立双协议运行归档，并仅在隔离策略库模拟一次 INSERT 失败。

`source_checks.py` 使用主重放的状态副本，在额外回环端口 24904 验证安装工厂未接、历史定位 Profile 的精确身份以及问项字段删除。可用 `JIMU_STAGE_E_SOURCE_PORT` 指定源验证端口。`verify_evidence.py` 从录制 DOM 逐条核对四条协议结果，并复查三种尺寸的 PNG 和页面几何。

`browser/http.json.gz` 保存浏览器和独立 HTTP 请求及响应。每幅 PNG 的同名 DOM JSON 保存视口、页面宽度、面包屑、焦点、折叠和可见文字。`browser/summary.json` 保存断言所用的精确引用、SQLite 摘要与指标。`browser/index.json` 是所用的受控索引。归档与 SQLite 快照可从 `controlled-state.tar.gz` 提取，在提取目录下对每条执行复读，查询本身只读。

```sh
.venv/bin/python -m jimu_host.execution_cli --archive /absolute/extracted/state/archive show --execution-id=stage-e-objects-evaluated
.venv/bin/python -m jimu_host.execution_cli --archive /absolute/extracted/state/archive show --execution-id=stage-e-legacy-evaluated
sha256sum -c artifacts/v3_2_stage_e/SHA256SUMS
```

在相同产品提交且没有未暂存变更时重放门禁。发生测试进程终止时按 AGENTS §6.4 熔断。

```sh
bash artifacts/v3_2_stage_e/gates.sh
```
