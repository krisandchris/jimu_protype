# FE2-SAVE-LEAVE 第一次返工

固定候选 `4f6752d4044e5d3f970bf1625b8f91a359ae6e3d`，Git tree `02cb6450b0cfd0c12ffa8497e237e5fe19374d35`。原验收材料位于[上一级](../README.md)。

点击保存后，工作台显示「保存中」，并暂停面包屑和侧栏的离开操作。重复提交和编辑字段也同时锁定。响应到达后再恢复工作台导航。关闭或刷新由浏览器处理，状态提示明确说明已发出的请求仍可能落库。收到失败或无法确认结果时保留编辑内容，恢复编辑、重试和正常离开。

## 受控时序证据

| 阶段 | 1440×900 | 1280×800 |
| --- | --- | --- |
| 点击保存，浏览器请求尚未转发 | [1440](01_pending_1440.png) | [1280](01_pending_1280.png) |
| 真实 SQLite 已写入，回包仍暂缓 | [1440](02_receipt_held_1440.png) | [1280](02_receipt_held_1280.png) |
| 回包完成后主动导航至规则试算 | [1440](03_after_navigation_1440.png) | [1280](03_after_navigation_1280.png) |
| 真实版本冲突后仍可编辑 | [1440](04_failure_editable_1440.png) | [1280](04_failure_editable_1280.png) |

[原始请求、响应、SQLite 回读及 DOM](save-navigation.json)记录了两个隔离数据库中的相同结果。请求和响应均由 Playwright 原样转发。

- 保存前确认丢弃，浏览器保存请求为零，SQLite 目录逐条相同。
- 保存中点击清单面包屑、工作台面包屑和规则试算侧栏均继续停在编辑器，未打开丢弃提示。分别在发送前和后端已提交但回包尚未交付时执行。
- 正常保存仅产生一次浏览器请求和一次真实写入，返回 HTTP 200。发布版 `1` 完整不变，新版 `1.draft.1` 与回包相同。迟到回包到达时仍是同一编辑器。随后主动执行返回和跨页导航，页面稳定在规则试算。
- 失败分支在浏览器请求被暂缓时，通过独立真实 API 插入同目标版本 `1.draft.2`，写入不同 AST。浏览器原样请求收到真实 HTTP 422 `revision_conflict`，前后 SQLite 目录相同。用户继续修改后还能正常丢弃并返回。每个视口合计两个浏览器保存请求，独立竞争写入另计一次。
- [原五态双视口复验](five-states-dom.json)均为零 console.error 和 pageerror，保持宽度、页头及主操作约束。额外的故意 422 探针在每个视口有一条 Chromium 网络诊断，原样存入 JSON。探针的页面异常和其他 console.error 均为零。

## 门禁与复跑

本次为 L1 前端行为和验收脚本返工。API、生成契约、Python 源码与测试、冻结契约、夹具和原型相对原候选均无差异。API 生成和双环境 Python 全量未触发。为后续独立测试修订了双环境入口，打印 Git 提交和 tree，校验前后受测路径无工作区改动，并让两个 Python 环境解析当前快照源码。

- `cd frontend && npm run typecheck && npm run build && npm test` 退出 0。Node 20.19.6、npm 10.8.2、Vite 7.3.8、Vitest 3.2.7。9 个测试通过，含 3 个 FE-2 用例。[绑定 Git 输入的原始日志](frontend.log)
- `node artifacts/fe2_review/review.mjs --save-navigation` 和 `node artifacts/fe2_review/review.mjs` 均退出 0。使用 Playwright 1.60.0、Chromium 148.0.7778.96、Python 3.11.14、FastAPI 0.165.0、Pydantic 2.14.4。
- `node --check` 检查两个浏览器脚本，`bash -n` 检查双环境门禁脚本，`git diff --check` 检查差异，均退出 0。

```bash
# 在固定候选上运行。也可用证据提交复跑，其产品源码字节一致。
export FE2_PLAYWRIGHT=/absolute/path/to/playwright/cli.js
FE2_OUT=/tmp/fe2-save-navigation node artifacts/fe2_review/review.mjs --save-navigation
FE2_OUT=/tmp/fe2-five-states node artifacts/fe2_review/review.mjs

# 供后续获授权的独立 Test 绑定当前完整提交树。
set -o pipefail
bash artifacts/fe2_review/gates.sh "$PWD/.venv" /path/to/pydantic-2.7.0-venv 2>&1 | tee /tmp/fe2-final-dual-gates.log
```

变更文件为 `frontend/src/algorithm/{Algorithm.tsx,RuleEditor.tsx,Algorithm.test.tsx}`、`artifacts/fe2_review/{gates.sh,review.mjs,save-navigation.mjs,save-navigation/}`。本轮新增两个可控 Promise 的 Vitest 回归。浏览器探针用独立 SQLite，执行结束自动清理数据库，归档的是写入前后逐条读回的声明。

未执行全量回归（留待里程碑签收）
