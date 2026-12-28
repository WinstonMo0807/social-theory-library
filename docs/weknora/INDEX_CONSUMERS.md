# 从原文召回到索引退出的检查记录

2026-12-28 10:34。开发分支 codex/weknora-standard-20261224，基点 `85782ef4ac03c9950b1763dd75c96fb4e2f68e39` 上的工作树。保留当前服务和数据。生产未切换。

## 查到的问题和修复

[公众通道](../../api/catalog/services/retrieval/search.py)经 retrieve_channel 设置 verify_generation_index。原先 [discovery_candidates](../../api/catalog/services/discovery_projection.py) 会先核对 Meilisearch 活动索引，再走任何候选。因而即使 Standard 有正确的绑定和原文，旧索引不可用时也会中止。仅调用下层函数的测试漏掉了这条路径。

* 现在只在选择旧索引时检查它的身份。无 Standard 配置、基线、知识入口、策展及真实回退仍执行旧检查。成功且确实无匹配时保留空结果。符合条件的精确引文仍在本地校核。未修改默认后端或现有网页/API 形状。
* [Standard 适配](../../api/catalog/services/retrieval/weknora.py)继续用 STL 当前发布代次、来源、锚点及修订验证。返回后重新查询代次和可读范围，包括超时和空响应。变化时返回 provider_scope_changed，清空本次候选和范围，停止后续扩展、章节补读、辅助检索及重排。真实运行仍要核对每个通道与任务最终返回时的权限。
* 向量服务成功返回错误维度或错误制品时，旧回退会再次计算同一问题。现在将结果或拒绝记录限于本次请求，按制品、维度、原问题分开。退回关键词时不再重复调用错误模型，正常向量可以复用。原有超时和限额继续生效。
* 本轮只验证到现有小范围适配，最多 120 个来源范围、2,400 个窗口。全馆导入、独立实验引擎和书库公开通道是三条不同路径。不能用改动解释旧盲题分数，也不能把全馆实验算作公开通道已能承载全馆。上游代码无改动。

## 证据

[21 个通道检查](../../api/tests/test_provider_boundary.py)从真实 Django 通道入口进入，使用本机内存数据库、合成修订与拦截的 Standard、旧索引和推理请求。先记录 14 项中 10 项失败，补测后又定位两种重复计算，分别从两次降至一次。真实读者延迟、模型总成本和对学者问题的精度尚未测出。本轮没有开启新题或改动旧评分。

[12 个断线检查](../../api/tests/test_index_outage.py)仅在测试进程拦截 HTTP 传输，目标为回环假地址，未触发远程操作。首轮有四例在 HTTP 客户端初始化时遇到环境代理语法 InvalidURL，尚未走到模拟连接。测试隔离代理解析后通过。当前命令行中可单独复现初始化问题，不能推断到线上进程或站点同步失败。没有修改系统代理、网络或认证。

|操作|连接中断时观察到的结果|退出前还要核对|
|---|---|---|
|公开原文|必需模式报错，可选模式返回 None|[两个旧调用处](../../api/catalog/views.py)的有权结果与空结果、超时分别验证|
|命题与旧语义|命题回到数据库，附错误类型。语义请求一次后报错，不放宽过滤|[阅读端](../../api/reading/library_retrieval.py)与 [V2](../../api/catalog/services/semantic_search_v2.py)在真实资料下核验最终回答与拒绝|
|旧召回、条件向量和深度索引|旧召回两种分页都报告不可用。条件向量和深度撤回在身份检查即停止|替代向量来源前保留旧索引，未启用额外向量库|
|撤回及备份|Discovery 外部枚举失败时 SQL 投影保留。备份查版本失败时停止。旧 remove_asset_from_index 在可选模式吞掉连接异常，返回 None|[pipeline](../../api/ingestion/services/pipeline.py)只有导入，未查到直接调用。不能据此声称线上漏撤或撤回成功。需核实真实异步入口、旧文献撤回、查询隔离、失败重试和备份恢复|

## 两套目录及覆盖范围

对 12 个在运行的进程用工作目录核对落盘源码。5 个 API 进程、worker、query、index、ingestion、beat、r2-staging 各 1 个，另有 Meilisearch 1 个。应用进程目录为 native-lan-20261122 下 private/assistant-release-20261129/api。进程身份、角色和目录在扫描前后相同。未证明内存中加载的模块逐个等于磁盘副本。旧检索进程这一刻 RSS 为 25,440 KiB，不能从中推算节省的内存，亦未测得整机净变化。

扫描 API 的 catalog、reading、ingestion、config、distribution、common、accounts，排除迁移及测试。按路径和 SHA-256 对比 977 个开发文件和 784 个运行目录文件。同名相同 754、同名不同 30、开发独有 193、运行独有 0。直接标记涉及 20 个文件的 55 处函数或模块，运行目录为 19 个文件的 54 处。两侧有差异的相关文件是 discovery_projection.py、config/settings.py 和仅开发版有的 condition_recall.py。

下表分子为隔离测试期间观察到执行的不同标记行数，分母为语法树中含地址、相关调用或配置的不同源码行数。36 个文件 419 项测试通过，29 个去除参数的测试名触发 11 个文件中的 25/97 行。标记不等同网络调用。未覆盖行和动态导入均不能判定无消费者。

|相对 api 的文件|函数或模块|执行行数 / 标记行数|
|---|---|---|
|[catalog/management/commands/benchmark_discovery_search.py](../../api/catalog/management/commands/benchmark_discovery_search.py)|`Command.run`|0/4|
|[catalog/management/commands/prepare_v304_search_indexes.py](../../api/catalog/management/commands/prepare_v304_search_indexes.py)|`Command.handle`|0/3|
|[catalog/management/commands/prewarm_semantic_model.py](../../api/catalog/management/commands/prewarm_semantic_model.py)|`Command.handle`|0/4|
|[catalog/services/claims/indexing.py](../../api/catalog/services/claims/indexing.py)|`_base_url`、`ensure_claim_index`、`_fetch_revision_document_ids`、`_sync_claim_documents`、`search_claim_index`|4/9|
|[catalog/services/discovery_indexing.py](../../api/catalog/services/discovery_indexing.py)|`wait_index_task`、`ensure_index`、`remove_source`、`_commit_keyword_batch`、`_retire_obsolete_windows`、`_cached_native_vectors`、`_commit_semantic_batch`、`_write_chunk`、`_activate_generation`、`finish_builds`|5/13|
|[catalog/services/discovery_projection.py](../../api/catalog/services/discovery_projection.py)|`meili`、`verify_generation_index`、`_author_document_filter`、`discovery_candidates.search`、`candidate_search`|5/6|
|[catalog/services/retrieval/condition_recall.py](../../api/catalog/services/retrieval/condition_recall.py)|`vectors_for_hits`|1/2|
|[catalog/services/retrieval/deep_index.py](../../api/catalog/services/retrieval/deep_index.py)|`project_document`、`remove_source`|1/4|
|[catalog/services/retrieval/deep_pipeline.py](../../api/catalog/services/retrieval/deep_pipeline.py)|`_eg2_candidates`|0/2|
|[catalog/services/search_backend.py](../../api/catalog/services/search_backend.py)|`external_passage_ids`|1/1|
|[catalog/services/semantic_index_consistency.py](../../api/catalog/services/semantic_index_consistency.py)|`_remote_document_identity`|0/1|
|[catalog/services/semantic_indexing.py](../../api/catalog/services/semantic_indexing.py)|`index_semantic_documents_in_batches`、`ensure_semantic_index`、`_indexed_semantic_asset_document_ids`、`_remove_stale_semantic_asset_documents`、`_reuse_catalog_vectors`、`remove_semantic_asset`、`semantic_index_document_count`|4/13|
|[catalog/services/semantic_search.py](../../api/catalog/services/semantic_search.py)|`_post_semantic_search`|1/1|
|[catalog/services/semantic_search_evaluation_environment.py](../../api/catalog/services/semantic_search_evaluation_environment.py)|`evaluation_write_guard`、`_meili_index_stats`、`_index_evaluation_asset_in_batches`|0/3|
|[catalog/services/system_health.py](../../api/catalog/services/system_health.py)|`_semantic_probe`|1/3|
|[config/settings.py](../../api/config/settings.py)|`<module>`|0/1|
|[distribution/index_backup.py](../../api/distribution/index_backup.py)|`index_backup_configured`、`_request`、`capture_search_index`|1/7|
|[ingestion/management/commands/check_library_pipeline.py](../../api/ingestion/management/commands/check_library_pipeline.py)|`pipeline_status`|0/1|
|[ingestion/services/indexing.py](../../api/ingestion/services/indexing.py)|`_wait_task`、`ensure_passage_index`、`_indexed_asset_document_ids`、`_remove_stale_asset_documents`、`_passage_payload_is_current`、`index_asset`、`remove_asset_from_index`|1/12|
|[ingestion/services/system_health.py](../../api/ingestion/services/system_health.py)|`system_health_snapshot`、`run_end_to_end_self_test`|0/7|

另核对 [书目](../../api/catalog/services/catalog_search.py)的发布快照、[分区查找](../../api/catalog/services/scoped_search.py)的 ORM 逻辑，未在这两份代码发现直接标记。开机检查 [stl_boot_health](../../deploy/macos/stl_boot_health.py)、运行台 [operations_checks](../../apps/stl-operations-macos/api/catalog/services/operations_checks.py) 的代次、文档及查询检查和 [research_desk](../../apps/stl-operations-macos/research_desk.py) 的回环限制在扫描范围外，需分别迁移验收。

## 复查和回退

* 现有私有环境在工作树根目录将 evals/weknora、api 和既有隔离根放到 PYTHONPATH。执行 `nice -n 15 python -m maintenance.index_consumers`。沿用轻任务保护，暂停返回 42，未归类返回 1。只读取进程、工作目录和源码，结果另存于私有目录。[扫描器](../../evals/weknora/maintenance/index_consumers.py)只记录相对路径、函数、行号、摘要和进程计数等，不写参数、查询或正文。另有 [9 个检查](../../api/tests/test_index_consumers.py)覆盖缺失、进程变化、别名、链接、解析中断和未归类文件。
* 私有目录 `index-inventory-rx9a9hku/inventory.json` 摘要 `36a36e8e5d18673859796fdeb4fbd5ef6574140d8aed6e7993d0db596dbcaa25`。Python 3.12 的 pytest 进程注册 Coverage，输入 API 绝对目录、此次 workspace.references 和独占新文件。运行前重扫并检查摘要及标记与当前源码一致。清单和轨迹位于 `revisit-regression-i2zazy3j`，observed.json 摘要 `42649b8d5c7e97cc43bec0805850e01c3f8a15b4489260e536409d89a14dd84b`。不含测试参数和局部变量。
* 合并去重后 `revisit-regression-pb6l4gm4/tests.json` 共 97 个文件。内存 SQLite、单线程、禁写 pytest 缓存，`python -m pytest --nomigrations -p no:cacheprovider --tb=short` 通过 1,521 项，75 条既有静态目录、Celery 和 SWIG 提醒。日志摘要 `eb12681d33a2e650641515d0c78abb4244c4c27c21a5634179de3cb4a24ce546`。不累加前述小批。
* [新研究登记](../../evals/weknora/d2_scholar_plan.py)保留 29 件历史输入验证。对比私有 word-survey 恢复树，登记完整的原文投影、通道及适配器组合，半更新、未知版本和无关漂移仍拒绝。实际只读算得新程序登记值 `5a2eb231976dd285747162cd3efdbb7c4a1fdc46b86fcd91106b714dbd05b07c`。尚未生成新题或签发新试验。旧计划、答卷、旧程序和得分保持原样。新题须另行封存，禁止套用旧签名。
* 无数据迁移。保留旧主服务与回退配置，私有补丁 provider-boundary 接在 word-survey 后。在独立副本还原前一树及其对应旧配置，先做同代次与范围复验。禁止只回退组合中的一个文件。停用须另有原文、命题、策展、同步、备份恢复、管理、真实资源及学术评测证据和授权。
