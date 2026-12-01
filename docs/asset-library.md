# 本地声明态资产库

在仓库根目录安装开发依赖后，使用 `python -m jimu.control_plane.cli --db /path/to/library.sqlite`。数据库的父目录须已存在。每条命令在独立进程中运行，成功时向标准输出写 JSON，操作失败时向标准错误写具名的 JSON 错误并返回 1。文件参数可用 `-` 从标准输入读入。

升级已有库时先执行 `python -m jimu.control_plane.cli --db /path/to/library.sqlite initialize`。该命令可重复执行。查询通过 SQLite 只读连接工作。升级时只有在报告和选报锁表均未出现的库中，既有发布才登记为报告功能前的历史版本。在报告功能已上线的库中，已有锁会被保留，缺少可核验关联的发布需要以新场景版本重新签发。

适用规则已有阶段 C 报告时，`publish release.json --evaluation-reports selections.json` 接受精确 `rule_ref` 与 `report_ref` 数组，按每个规则恰好一份核验。合法选报与发布在同一事务中保存。使用 `read-evaluation-lock release-ref.json` 核对已签发关联。旧 P/R 数据可由 `--offline-evidence evidence.json` 或 `JIMU_OFFLINE_EVIDENCE` 提供。

| 命令 | JSON 输入 | 输出 |
| --- | --- | --- |
| `import assets.json [--review review.json]` | 单份资产对象或资产数组，每份须有 `asset_type` | 按输入顺序返回精确引用 |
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

省略声明自身的 `content_hash` 时沿用 M2.1 的签名及默认生命周期。提供摘要时须保留显式生命周期，并由现有签名函数核对正文。版本号由调用方指定。资产的幂等键为 `(asset_type, asset_id, version)`，场景发布的幂等键为 `(scenario_id, version)`。相同规范正文重投返回原引用。同键正文不同，包括只改展示元数据，返回 `revision_conflict`。批量导入遇到冲突时整批回滚。

### 共享资产发布前影响审查

导入新的 `published` Subject、Question 或 Tool 时，库在写事务内查找已发布且未弃用的 Rule 对同一业务 ID 的精确引用。同批引入的 Rule 也参与比较。版本号作为不透明标识，比较以 Rule 实际锁定的版本为准。对于 Question 和 Tool 输出，删除或改变 AST 使用字段的规范类型或状态约定需要审查。未被使用的字段和保留字段契约的 Prompt 改动可直接升版。Subject 分类和 Tool 步骤实际所需的 scope 或输入 Schema 改动也纳入审查。

有破坏性影响时，`import` 返回 `breaking_change_requires_review`，错误的 `impacts` 列出旧资产锁、候选锁、Rule 锁、路径及字段。这次写入整批回滚。审查人逐项确认旧 Rule 继续使用原资产锁，给出处理理由，再提交原候选和 review 文件。例如以下命令以 `error.json` 保存首次拒绝的标准错误输出，并在完成审查后保留审核结果。

```sh
python -m jimu.control_plane.cli --db library.sqlite import candidate.json 2>error.json
jq '{reviewer: "parking maintainer", rationale: "旧盲道规则继续使用旧版字段；新版场景选择更新后的车位规则。", decision: "retain_exact_rule_locks", impacts}' error.json > review.json
python -m jimu.control_plane.cli --db library.sqlite import candidate.json --review review.json
```

Python 使用 `ImpactReview.model_validate_json` 加载同一文件，再通过 `library.import_json(candidate_bytes, review=review)` 提交。SQLite 在同一事务重新计算影响，并随新版本记录审查。影响集发生变化时返回 `impact_review_mismatch`，调用方据最新结果重新审查。`reviewer` 是本地操作员填写的审查记录。迁移到新版本的 Rule 需要自己的修订，显式更新依赖与 AST 锁，再由新场景清单选中它。旧发布仍可按旧锁回读。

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
