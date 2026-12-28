# 当前知识页的引用、撤回与历史

2026-12-25。衔接 [D2 规范](D2.md) 的 P6 和 [跨书发言的局部依赖](REPORTS.md)。这份记录对应 STL 后端当前知识页、公开导出和发布校验。没有改动 STL 网页、WeKnora 原生管理端、正式数据或已安装软件。

## 问题与决策

编辑工作区和检索已经检查依赖。原来的公开读取还会遇到三种问题。撤回底层判断，直接援引它的页面已不再显示相应段落，但间接引用这页的解释仍可见。已被新版取代的陈述仍会被当作当前依据。两个页面还可以互相作为来源。隔离库的三个测试在改动前分别复现。

现在 `api/catalog/services/knowledge_public.py` 在 `page_data` 与 `validate_page_publication` 两个入口逐层验证当前已发布的引用。公开 Markdown 导出复用 `page_data`。每次请求只复用当次已经核过的整页结果。显式栈区分正在核验的路径和已完成的路径。两路共同引用一个真实来源是允许的，不能仅靠循环互证。依赖事件即使没有送达，当前读取也按实际来源状态处理。

* 当前整页引用只标识页面，没有指定被引的段落。暂按整页核验。被引页为空或有失效来源时，引用方的该段暂不展示且不能依此发布。引用方有其他独立依据的段落继续保留。这一保守选择可能隐藏部分仍可成立的解释，后续精确到块的引用可以缩小范围。
* 只检查已发布正文。编辑工作区可能有更新的草稿，不能用草稿替代当时的正式内容。原始修订、草稿、署名及历史证据不改写。保留按标识直接查询符合历史访问条件的旧陈述。接口字段及前端代码不变。
* 不改变编辑权、发布权、权限校验或事件队列。尚未将此规则部署到正式环境，也没有用生产服务发布或撤回任何内容。这不包含对上游 WeKnora Wiki 异步同步、正式搜索索引收敛时间或多事务竞争的验收。

## 验证

新增 `api/tests/test_wiki_dependency_visibility.py`，使用项目既有测试夹具和内存 SQLite。端到端用例在隔离库调用真实的学术候选提交、ChangeSet 审核与应用、知识页发布、陈述撤回申请和发布入口。确认撤回还在草稿阶段时当前页面仍可读。发布撤回后，间接引用失效，独立段落仍可读，原来的两条证据和旧修订仍在。还检查了失效事件投递前、旧判断被替代、共享来源、循环、空页面、导出、草稿与发布版本不同。

实库只读盘点回执 `current-pages-a8ef73d62d4811192f88bdb3fa8479e27bbcbd8dde4273fadd7e3bf5e402ae4b.json`。在本次 STL 连接中，按 KnowledgePage 的 status 等于 published 过滤，结果为 0。未能在真实的已发布页面上确认受影响数量或延迟。这一统计不代表没有校订原文、其他策展成果、待核页面或隔离环境中的 WeKnora Wiki。

扩大回归第一次跳过迁移，362 项通过，9 项失败，缺少学科、推荐等初始数据。完整执行迁移后 371 项通过，增加真实服务路径的隔离测试后全部 372 项通过，80 条已有静态目录及绑定库警告。最终日志 `d2-20261225/wiki-test-VQKViUAo`，SHA256 `aa7d1c2cdff8cf3a96170aafb074429761d5cc8d84c782533f75c7eba4f5e908`。没有通过改配置或跳过失败用例消除问题。`d2_verify.py` 在改动后再次只读核对原 58 版、6 阶段、444 个基础对象和封存问题散列通过，未发起推理。

复现用私有运行目录的现有 Python 和 TrialGuard。运行前查人工控制状态，按既有压力保护暂停。切到 api，测试进程限定 DATABASE_URL 为 `sqlite:///:memory:`、CACHE_URL 为空、REDIS_URL 为 `redis://127.0.0.1:1/0`。使用单独的临时目录，`-c pytest.ini -p no:cacheprovider -o tmp_path_retention_policy=all -o addopts= -q --tb=short`，不要跳过迁移。完整测试文件范围为

```text
tests/test_wiki_dependency_visibility.py
tests/test_public_knowledge_control_v303.py
tests/test_knowledge_growth_read_model_v302.py
tests/test_knowledge_studio_convergence_v302.py
tests/test_knowledge_matrix_v231.py
tests/test_knowledge_preview_version_20261023.py
tests/test_knowledge_studio_v300.py
tests/test_report_wiki.py
tests/test_speaker_choice.py
tests/test_source_reading.py
tests/test_scholarly_context.py
tests/test_academic_review.py
tests/test_knowledge_core.py
tests/test_social_semantics.py
tests/test_knowledge_publication_review_20261023.py
tests/test_knowledge_history_20261023.py
tests/test_knowledge_publish_owner_20261023.py
tests/test_public_knowledge_core_consumers_v301.py
tests/test_academic_reading.py
tests/test_weknora_theory.py
tests/test_weknora_matched_shelf.py
tests/test_weknora_research_tasks.py
tests/test_mac_retrieval_budget_20261117.py
tests/test_mac_social_candidate_20261117.py
tests/test_weknora_compilation_trial.py
tests/test_weknora_stack.py
tests/test_weknora_evidence_bench.py
tests/test_weknora_pair_control.py
tests/test_weknora_conditions.py
tests/test_weknora_experience.py
tests/test_weknora_edition.py
tests/test_weknora_phase2.py
tests/test_weknora_standard.py
../apps/stl-operations-macos/tests/weknora_control_test.py
```

## 重新构建与撤销

按 [REPORTS](REPORTS.md) 的恢复顺序在单独副本应用前六步，输出树为 `4cfd64059cddeb922ea9344d839d3514a77f4ded`。再从私有目录 `d2-20261225/restore-1798137118804707000` 依据 `manifest-publication.json` 检查第七步 `d2-publication.patch`。需要旧行为时在独立副本停在第六步。本步不需要正式数据迁移，原有未提交工作树、旧包和所有测试资料保留。Mac 独立候选继续使用 build-Bf0S5kay，本步只涉及服务端代码和隔离测试。
