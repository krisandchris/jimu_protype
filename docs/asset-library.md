# 本地声明态资产库

在仓库根目录安装开发依赖后，使用 `python -m jimu.control_plane.cli --db /path/to/library.sqlite`。数据库的父目录须已存在。每条命令在独立进程中运行，成功时向标准输出写 JSON，操作失败时向标准错误写具名的 JSON 错误并返回 1。文件参数可用 `-` 从标准输入读入。

| 命令 | JSON 输入 | 输出 |
| --- | --- | --- |
| `import assets.json` | 单份资产对象或资产数组，每份须有 `asset_type` | 按输入顺序返回精确引用 |
| `get question question-ref.json` | Question 精确引用 | 声明及当前生命周期 |
| `references rule rule-ref.json` | Rule 精确引用 | 前向引用，包含 AST 字段和路径 |
| `impact question question-ref.json` | Question 精确引用 | 直接引用和选中该版本的场景发布 |
| `publish manifest.json` | `ScenarioReleaseSpec` 版本清单 | 场景精确发布引用 |
| `export release-ref.json` | 场景精确发布引用 | 可重新验签的规范 `DeclarativeSnapshot` |
| `read release-ref.json` | 场景精确发布引用 | 现有 `PublishedSnapshotV1` 读视图 |
| `rebuild-index` | 无 | 从资产声明及已签发清单重建派生索引 |
| `deprecate question question-ref.json` | Question 精确引用 | 标记为 `deprecated` 的声明 |
| `delete question question-ref.json` | Question 精确引用 | 删除拒绝原因 |

Python 用法如下。引用均为现有的 `AssetVersionRef`，包含 `asset_id`、`version` 和 `content_hash`。

```python
from pathlib import Path

from jimu.control_plane import AssetLibrary, validate_declarative_snapshot

library = AssetLibrary("library.sqlite")
references = library.import_json(Path("assets.json").read_bytes())
release = library.publish_json(Path("manifest.json").read_bytes())
snapshot = library.export_snapshot(release)
assert validate_declarative_snapshot(snapshot) == []
view = library.read_release(release).published_inputs
```

省略声明自身的 `content_hash` 时沿用 M2.1 的签名及默认生命周期。提供摘要时须保留显式生命周期，并由现有签名函数核对正文。版本号由调用方指定。资产的幂等键为 `(asset_type, asset_id, version)`，场景发布的幂等键为 `(scenario_id, version)`。相同规范正文重投返回原引用。同键正文不同，包括只改展示元数据，返回 `revision_conflict`。资产修订使用新版本，调用方通过 `impact` 查看旧版本的依赖和 AST 字段，再显式更新下游声明及清单。批量导入遇到冲突时整批回滚。

独立导入可以先登记尚未闭合的声明。签发时按清单取出精确版本、通过 M2.1 门禁，将锁、完整快照及索引放入一个 SQLite 事务。并发写操作由 SQLite 串行化，同键异内容保留首次提交。失败事务回滚本次发布和索引，此前独立提交的资产保留。每份已发布快照保存签发时的成员正文和生命周期。弃用保留原身份和引用，阻止后续新发布，但已有发布仍可按原锁回读。首版所有版本都保留，删除尝试对受引用版本返回 `asset_in_use`，其他版本返回 `immutable_revision`。Subject 父关系只带业务 ID，具体版本在场景清单中解析，因此影响查询里会保留这种关系的 ID 形态。

## CPU 离线复验

从仓库根目录运行。测试使用仓库已有的口罩及停车声明，通过独立 CLI 进程读写。测试目录中的 `inputs`、`commands` 及 `archived-*` 保存 JSON 请求、命令参数、退出状态及标准输出和错误。

```sh
python -m pip install -e '.[dev]'
evidence_dir=$(mktemp -d /tmp/jimu-asset-library.XXXXXX)
pytest -q tests/control_plane/test_asset_library.py --basetemp "$evidence_dir/cli"
ruff check src/ tests/
mypy --strict src/
pytest -q
pytest -q tests/architecture/test_layer_boundaries.py
python -m jimu.contracts.verify_schemas
```
