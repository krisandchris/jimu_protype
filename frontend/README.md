# JIMU 声明态工作台

页面目前提供场景发布前的快照校验。开发服务器将同源的 `/api` 请求转发至 `127.0.0.1:8000`。部署 `dist/` 时也需将同源的 `/api/` 路径转发给 FastAPI。

## 本地启动

在仓库根目录安装 Python 开发依赖并启动 API。仓库内的 OpenAPI 快照使用 Python 3.11、Pydantic 2.14.4 和 FastAPI 0.165.0 导出。

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]' 'pydantic==2.14.4' 'fastapi==0.165.0'
.venv/bin/python -m uvicorn jimu.api.app:app --host 127.0.0.1 --port 8000
```

在另一终端运行下列命令。Node.js 使用 20.19+ 或 22.12+。

```sh
cd frontend
npm ci
npm run generate:api
npm run typecheck
npm run build
npm run dev
```

打开 Vite 输出的地址。点击「校验快照」会提交当前编辑器的内容。内置示例来自 `examples.m3_2_mask.scene.mask_release()` 返回的声明快照。可以替换为通过资产库导出的其他快照。

## 边界与生成

- `src/jimu/api/app.py` 的 `POST /api/v1/releases/validate` 接收 `snapshot_json` 字符串，保留 JSON 原文，使控制面的重复键检查仍然生效。调用既有 `validate_declarative_snapshot(..., read_version=1)`，直接返回 `PublicationReadV1`。通过时包含快照，未通过时列出问题码、路径及原因。校验操作不写资产库，也不派发推理。
- `npm run generate:api` 从实际 FastAPI 应用导出 `frontend/openapi.json`，用 `openapi-typescript` 生成 `src/api/schema.d.ts`，再生成绑定这些路径、方法和响应类型的 `openapi-fetch` 客户端。组件直接使用生成类型。领域字段与 `structured_prompt` 均沿用后端契约。
- 生成脚本默认使用仓库的 `.venv/bin/python`，也可通过 `JIMU_PYTHON` 指定解释器。更新接口时一起提交 OpenAPI 与客户端产物。可用 `npm run check:api` 检查已存产物是否与当前导出环境一致。
- 视觉基准为 `docs/ui/jimu_v3_1_workbench.html`。配色、字族、阴影和侧栏尺寸取自该原型。React 交互独立实现，正式界面禁止引入原型单文件 JS 和「原型测试视角切换」。
