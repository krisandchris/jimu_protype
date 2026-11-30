# FE-4 复跑

在报告注明的产品候选提交上运行。命令使用现有 Python 3.11 环境、Node、前端已锁定依赖和 Playwright Chromium。`FE4_PY314_ENV`、`FE4_PY27_ENV` 分别指定 Pydantic 2.14.4 和 2.7.0 的环境目录，名称沿用本次门禁脚本的参数。脚本从两个环境分别验证依赖和模块的实际导入位置。

```bash
bash artifacts/fe4_review/gates.sh
```

设置 `FE4_PARALLEL_ENVS=1` 可让两个隔离 Python 环境分别启动。每个环境内部的静态检查、pytest 与 Schema 检查仍按顺序各执行一次。

通过命令行门禁后运行浏览器。`FE4_PLAYWRIGHT` 是已安装的 Playwright `cli.js` 的绝对路径，`FE4_TAILWIND_CDN` 可选，指向已保存的 Tailwind CSS 3.4.17 CDN 脚本副本。省略 `FE4_TAILWIND_CDN` 时，原型按文件中的 URL 加载此依赖。`FE4_CHROMIUM` 可选，安装了 Playwright 自带浏览器时可省略。`FE4_OUT` 可指向独立输出目录。

从证据提交取 `artifacts/fe4_review/review.mjs` 至产品候选工作目录以复用同一采集脚本。证据阶段补充了固定视口截图及 FastAPI 日志存档，产品代码使用候选 SHA。复跑命令中的 `FE4_PRODUCT` 由所在候选确认。

```bash
FE4_PRODUCT=$(git rev-parse HEAD) \
FE4_PLAYWRIGHT=/absolute/path/to/playwright/cli.js \
node artifacts/fe4_review/review.mjs
```

脚本分别创建两个视口的隔离 Vite、FastAPI 和 SQLite 实例。常规流程使用 FE-3 已标注的离线数据和固定宿主安装探针，绑定期间探针会记录任何实际派发。另启受控实例，通过已存在的测试安装和 `ExecutionTasks.run` 写出真实工程测试归档，明确以 `controlled` 标注事件时间和点位来源。测试会逐条对照生产 API 的反馈结果与索引及宿主 `ExecutionTasks.show` 的归档读回。

原型直接从只读 `docs/ui/jimu_v3_1_workbench.html` 加载。浏览器报告保存每一步的页面 HTML、截图、DOM 样式度量及 HTTP 请求和响应。故意拒绝和并发切换操作单独记录诊断。正常产品实例未配置现场索引。
