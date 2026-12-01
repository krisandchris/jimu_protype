# 本地 Bundle 构建与部署登记

先用 [声明态资产库](asset-library.md) 签发场景，保留发布命令返回的完整 `AssetVersionRef`。工程配置 JSON 随项目纳入版本控制，由 `BuildConfiguration` 校验。配置包含 `configuration_id`、`version`、`compiler_version`、`engineering_manifest` 和 `graph_settings`。`M3.1/2` 要求图配置，`M2.2/1` 使用 `null`。

在仓库根目录安装项目后，可从任意新进程运行以下命令。示例以 `release.json` 保存发布回执，以 `engineering.json` 保存工程配置。

```sh
python -m jimu_host.deployment_cli --db registry.sqlite build \
  --library library.sqlite release.json engineering.json > build.json
build_digest=$(jq -r .build_digest build.json)
python -m jimu_host.deployment_cli --db registry.sqlite get-build "$build_digest"
python -m jimu_host.deployment_cli --db registry.sqlite export-bundle "$build_digest" > bundle.json
```

构建从资产库按完整发布锁回读已准入快照，并调用 `compile_bundle`。构建摘要由发布锁与工程配置锁共同派生，配置锁包含编译协议和全部工程输入。`bundle_digest` 是 Bundle 封签，`bundle_bytes_digest` 是导出文件完整字节的 SHA-256。历史构建可按原摘要直接回读。重投执行编译并核对已登记原文。同一配置 ID 和版本出现不同规范正文时返回 `configuration_conflict`，同一构建身份出现不同结果时返回 `build_conflict`。

宿主在构建和绑定前核对规范签发的精确发布与评测准入。新构建在同一事务保存资产库路径、精确构建与发布关联，以及签发报告锁或可核验的历史边界。用 `check-admission <build_digest>` 可以重新核对这组信息。资产库迁移或移动后，`check-admission` 与 `bind` 可通过 `--library` 指定能够证明相同关联的库。

已有构建缺少来源登记时，`bind --library <library>` 可核验报告功能前的发布或首次相关报告前的签发。旧工作台的已选报告构建还需 `--evaluation-store <policy.sqlite>`，用工程配置版本锁定的原安装评测快照证明同一精确发布、工程、Bundle 和报告。缺少上述依据时需对合法签发的发布创建新的工程配置版本并重新构建。无可证关联、来源错配或锁损坏时返回具名拒绝，历史构建与安装回执仍可按原摘要读取。

编译器阻断时，构建记录保留原诊断与两份输入锁，可用标准错误中的构建摘要查回。编译阻断记录没有可导出的 Bundle。发布锁错误、请求格式错误、宿主安装异常和 SQLite 错误由入口报告。SQLite 同一事务提交配置及构建记录与 Bundle 字节，绑定回执用独立事务写入。SQLite 写入失败时，客户端可修复存储问题后重投原输入。

## 安装绑定

审批文件 `approval.json` 由部署批准方提供，包含独立的 `expected_bundle_digest` 和 `policy_lock`，后者包含精确的 `ranking_policy_ref` 与 `mapping_policy_ref`。宿主的可信 `module:factory` 是同一 Python 环境中的无参工厂，返回包含当前实际安装对象的 `AdapterRegistry`。应从批准的实际安装确定 Adapter、Renderer、模型和产物身份。工厂由操作者选择并在 CLI 进程内执行。

```sh
python -m jimu_host.deployment_cli --db registry.sqlite bind "$build_digest" approval.json \
  --registry site_host:installed_registry > binding.json
deployment_digest=$(jq -r .outcome.deployment_digest binding.json)
python -m jimu_host.deployment_cli --db registry.sqlite get-deployment "$deployment_digest" > trace.json
jq '.[0].build.release_ref' trace.json > bound-release.json
python -m jimu.control_plane.cli --db library.sqlite export bound-release.json
```

`bind` 调用正式 `bind_deployment`，成功回执携带部署摘要、安装快照身份、策略锁和解析出的角色绑定。语义校验失败会保留 Runtime 返回的原错误码、问题列表及期望与实测引用，命令返回 1，并在标准错误写入完整尝试记录。使用记录的 `attempt_digest` 执行 `get-attempt` 可回读成功或失败尝试。其余请求错误在标准错误中返回 `code` 和 `detail`。同文尝试只登记一次。相同 Bundle 和安装可由多个精确构建产生同一个部署摘要，`get-deployment` 返回全部已登记的关联，各自保留原构建与发布锁。

持久回执记录当时传入门禁的安装描述和实际绑定结果。运行进程须从可信安装重新取得 Registry 和可调用组件，携带独立批准锁复验 Bundle、角色、Renderer、模型与产物，使用 `bind_deployment` 建立该进程的绑定。图入口继续按原协议复验安装快照和锁。SQLite 的描述与回执本身无法提供进程内组件或证明模型健康、权重加载与推理质量。

## CPU 复验

测试用仓库中的口罩与停车发布声明以及两个受版本控制的工程配置。测试宿主安装可检测任何推理派发的探针，绑定不会进入模型或工具。脚本按独立测试审批文件核对 Bundle 与策略锁。这里的安装引用及调用次数属于功能测试证据。现场安装应由宿主按部署批准校验实际产物。

```sh
python -m pip install -e '.[dev]'
evidence_dir=$(mktemp -d /tmp/jimu-deployment.XXXXXX)
pytest -q tests/host/test_deployment_registry.py --basetemp "$evidence_dir/cli"
ruff check src/ tests/
mypy --strict src/
pytest -q
pytest -q tests/architecture/test_layer_boundaries.py
python -m jimu.contracts.verify_schemas
```

`cli` 子目录保留两场景的原始请求、命令参数、退出状态、输出、数据库及派发计数。覆盖独立库和不同进程哈希种子的原文重建、单个执行超时改动、场景发布升版、两级历史回读、绑定成功与错误绑定、关联追溯、重投与冲突、并发及事务回滚、编译诊断和旧协议查询。
