# 阶段 D 重放

从仓库根目录运行，使用仓库主 Python 环境和已安装的前端依赖。脚本只在新临时路径创建工作库。Playwright 需要提供其宿主项目的 `package.json`，Chromium 用可执行文件路径。原型本地重放使用与 HTML 脚本引用同版本的 Tailwind Play CDN 3.4.17 文件。

```sh
export JIMU_PLAYWRIGHT=/absolute/playwright-project/package.json
export JIMU_CHROMIUM=/absolute/path/to/google-chrome
export JIMU_TAILWIND=/absolute/path/to/tailwind-3.4.17.js
phase_work=$(mktemp -d)
bash artifacts/v3_2_stage_d/browser.sh "$phase_work"
bash artifacts/v3_2_stage_d/source_replay.sh "$phase_work"
bash artifacts/v3_2_stage_d/runtime.sh "$phase_work/runtime"
```

`browser.sh` 中的两个受控算法和评测输入源来自阶段 C 原始 seed。Chrome 通过 Vite 代理访问真实 FastAPI。主验收使用 24881–24883，补充来源验收使用 24886–24887。由 `source_replay.sh` 将主验收库和 Bundle 字节复制到单独状态目录，用新 FastAPI 进程读回。补充定位报告只使用拷贝中的单独标注集，N03 配置以冻结过的阶段 B 物理归档锁为输入。所有资源均为离线测试材料。

```sh
bash artifacts/v3_2_stage_d/gates.sh
```

门禁脚本要求 index 与受测产品字节相符，运行前端生成后再次核对。运行任何套件若发生终止，按 AGENTS §6.4 上报。

已执行浏览器证据在 `browser/` 内。主请求与响应可用 `gzip -dc browser/http.json.gz` 查看。补充节点与重启的请求、响应及 DOM 见 `browser/replay-restart.json.gz`。运行归档摘要保留可核验的引用、摘要、任务索引与消息角色。
