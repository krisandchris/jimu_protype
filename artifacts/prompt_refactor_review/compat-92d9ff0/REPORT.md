# 草稿观察预览 · Pydantic 2.7 兼容修复

新产品 `92d9ff0e2100f6c618af281f746053944fc23d76`，基准产品 `258a188d5aa126383a9445d8ca33e8903c232825`。基准在 Pydantic 2.7.0 上复现了独立终测指明的三条 `call-arg`。修复后的两个环境均通过 120 个源码文件的严格 mypy。 [前后退出码](exit-codes.tsv) · [截图入口与来源](../README.md)

## ① 门禁级别

L2。薄 API 加入共享契约层 `require_unique_keys` 的直接导入，因此追加主环境层边界和 Schema 导出。按工单在两环境运行严格 mypy 和公开预览 API 定向验证。

## ② 变更文件

- `src/jimu/api/capabilities.py` 直接使用问项字段校验器原本使用的 `require_unique_keys` 和同一 `question field` 标签。请求模型仍负责验证各字段。路由仍先核对精确引用和草稿生命周期，再用所提供的字段键做重复校验。原 HTTP 422 封装照常返回具名字段错误。
- `tests/api/test_capabilities.py` 补充断言重复字段的 422 响应包含具体字段 `visibility`。
- `artifacts/prompt_refactor_review/README.md` 分别标明当前产品和八张图的来源。兼容修复的新增日志、探针和报告集中在本目录。原截图及 DOM 来自 `258a188` / `14563a5`，核验 SHA-256 通过。 [路径和现有服务核验](logs/source-and-services.log) · [旧证据指纹](logs/existing-screens-and-evidence.log)

## ③ 实际命令与结果

两个既有独立虚拟环境来自独立 Test，均为 CPython 3.11.14、mypy 2.4.1、pytest 9.2.0。基准和修复分别用 Git 归档导出到临时目录。每个源码版本与 Pydantic 版本的 mypy 使用独立 `--cache-dir` 和 `--no-incremental`，仓库配置保持原样。 [主环境版本](logs/214-versions.log) · [兼容环境版本](logs/27-versions.log) · [mypy 命令](logs/mypy-commands.log)

| 命令 | Pydantic 2.14.4 / FastAPI 0.165.0 | Pydantic 2.7.0 / FastAPI 0.115.14 |
| --- | --- | --- |
| 基准 `mypy --strict --no-incremental --cache-dir <独立目录> src/` | 退出 0 | 三条 `call-arg`，退出 1 |
| 修复版同一 mypy 命令 | 120 个源码文件，退出 0 | 120 个源码文件，退出 0 |
| `ruff check src/jimu/api/capabilities.py tests/api/test_capabilities.py` | 退出 0 | 退出 0 |
| `pytest -q tests/api/test_capabilities.py`（隔离 pytest 缓存） | 11 通过，退出 0 | 11 通过，退出 0 |
| `python probe.py`，分别从两树导入应用，`cmp` 对比输出 | 8 个 HTTP 回执逐字节一致，退出 0 | 8 个 HTTP 回执逐字节一致，退出 0 |
| `npm run generate:api`，分别从两树生成后用 `cmp` 对比 | OpenAPI、类型和客户端逐字节一致，退出 0 | OpenAPI、类型和客户端逐字节一致，退出 0 |
| `npm --prefix frontend run check:api` | 提交中的生成物一致，退出 0 | 跳过，提交的生成物以主环境为准 |
| `pytest -q tests/architecture/test_layer_boundaries.py` | 59 通过，退出 0 | 本轮限主环境执行 |
| `python -m jimu.contracts.verify_schemas` | 226 Schema、17 fixture pairs，退出 0 | 本轮限主环境执行 |

API 探针核对初始基线 200、合法字段与提示词覆盖 200、两组具名重复字段 422、空字段列表 422、枚举重复 422、已发布覆盖 409、错误摘要 422，以及精确基线回读 200。有效覆盖的字段和模板只出现在工作副本，已保存契约始终一致。重复字段诊断中的 `alpha` 和 `visibility` 按原有排序返回。 [探针脚本](probe.py) · [主环境 HTTP 回执](logs/fixed-214-probe.log) · [兼容环境 HTTP 回执](logs/fixed-27-probe.log)

[定向命令](logs/commands.log) · [兼容环境基准报错](logs/before-27-mypy.log) · [兼容环境修复结果](logs/fixed-27-mypy.log) · [主环境生成物指纹](logs/214-compare-artifacts.log) · [兼容环境生成物指纹](logs/27-compare-artifacts.log)

## ④ 交接

未执行全量回归（留待里程碑签收）

原独立 Test 的两次全量结果归属 `258a188`。新候选交由协调者安排串行独立 Review/Test。现有验收 Vite 和 FastAPI 均返回 HTTP 200，未推送。
