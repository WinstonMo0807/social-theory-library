# 问题工作稿、共用原句与勘误影响

2026-12-25，第二十五步。沿用 [研究目标和 PDF 约束](D2.md)、[顺读口径](ORDERED_READING.md)、[相邻论证试验](ARGUMENT_TRANSITIONS.md)、[隔离回读](SHELF_LIVE.md) 和 [最近检索对照](COMPARISON.md)。分支 codex/weknora-standard-20261224，基线 85782ef4ac03c9950b1763dd75c96fb4e2f68e39。生产切换暂缓。STL 网页和原安装程序保持不变。隔离服务无需为本轮登录或启动。

## 为什么分开存问题、原文和解释

一处引文可以回答不同的问题，同一句中也可能同时有论断和限制。即使无法确认说话人，仍应能从问题回到可核的那段文字，也能知道另一个问题是否指向同一分句。工作稿保留三层记录。

1. [问题与补读](../../api/catalog/services/retrieval/chapter_inquiry.py)从四版八个试读单元的 1,493 句中重建资料范围。按原计划回放 538 句对应的 33 个机器拟问，包含先前 17 条提议、15 条暂缓和 1 条缺证。只把原问题与这次的指定原文送给本机模型，先前解释留在运行台供比较。原问题可能本身带有预设。这是编纂诊断，不参加新盲测。
2. [位置反查](../../api/catalog/services/retrieval/inquiry_locations.py)保留问题和可定位的原文，按同一整句与同一分句分别查回其他问题。原页、原句、称谓及转述动词均可独立核对。共享一段文字不构成理论继承，不能据此推断两个问题得到了相同回答。
3. 只有结构检查通过的解释才形成私有 Notebook 工作块。关系由引据指向释义，记录作用和依据。原文和完整句完全相同时不凭空复制第二个出处。撤掉拟问、回答、所依据的原文、页、关系或工作块后，再从仍有效的材料重建。旧回答仍可回查。机器称谓、立场和释义全部待审，禁止作为独立来源、正式检索增量或馆方结论。

## 样本怎么选，哪些会漏

同版范围内建立字词位置表，排除本段及邻接语境。重合的连续字串只计一次最高稀有度，防止连续二字重复加分。在上限五句、430 个字符中先给有条件、异议、否定、修正或注释信号且不超过 220 字的一句留位。全批有 3,092 句次与问题局部重合，实际补看 165 句次。没有重合词、超出试读范围或过长的原句仍可能漏掉。这一限制只适用于本次补读，全馆原文检索资格不受影响。

[执行程序](../../evals/weknora/d2_inquiry.py)第一版要求模型自行抄写引文，首个回答耗尽 610 个输出词元，按失败保存。保留第一次计划、程序副本和停机记录，不取残缺回答。第二版对照第一次计划锁定相同问句、原文、版本和选取次序。原文分句有编号，主据和补据限于原段，限定、异议、修正、例子各可选择一处或留空。禁止同一编号承担多种作用。模型填写的称谓须能在依据句中唯一找到，否则暂缓连线。没有选择的风险原句列在待核处。有限栏位不能证明已找全全章论证。

## 试读结果与可以得出的结论

[原文、关系及依赖回验](../../evals/weknora/d2_inquiry_audit.py)重建每次请求、原文选择与回答，使用已有普通测试读者通过研究引用与严格回切校验逐字一致。馆藏和控制材料分开计数。

|检查|实测记录|
|---|---|
|原文对照|四版 33 问选出 138 处分句，含另处 15 处、跨页 2 处。连同原句、发言线索等，去重复开 249 处，其中 10 处跨页。|
|解释能否连线|6 组结构合格，27 组暂缓。27 组的称谓均无法在主据和补据中唯一定位，其中 1 组还缺直接依据。16 组填写了角色等泛称，仅 1 处由规则识别出发言结构。未找到结构不能证明没有发言。|
|原提纲的变化|先前提议 17 组中 1 组此次保留，先前暂缓 15 组中 5 组此次通过，另 1 组缺证仍暂缓。判定方式改变，不能据此计算准确率增减。|
|可继续核读的 6 组|均跨句，2 组涉及另处。23 条待核关系涉及 12 处依据、5 处限定、4 处例子和 2 处异议，共 52 个私有工作块。每组都还有待查事项，均不进入正式索引。|
|反向链接和未读线索|7 个问题与其他问题共用整句，未出现共用同一分句。33 组均有未选的风险原句，共 154 句次。|
|撤回与复原|模拟撤回 196 次，累计隐藏 322 组次，保留 1,672 组次。195 次在该版仍有其他问题可查。另逐问撤下 33 次，反链无残留。未在正式 Wiki 执行撤回。|

模型填回的称谓能否唯一落在原文中，与这个人是否真的提出该判断是两件事。即使称谓能定位，仍须检查前后引号、转述、反驳、否定或某个历史时期的判断。不靠删掉称谓条件提高通过数。下一轮应把原文明示的人名、角色和不能确定的发言分开，允许保留无姓名的原文证据，待核问题不能替代独立的检索题。

## 区分读不懂、选错位置和字段填错

[八个合成控制](../../evals/weknora/d2_inquiry_control.py)只改变是否明写发言者、是否存在限制句、主据排第一还是第二。所有组合和预期字段先锁定，沿用相同模型和分句协议。此项不计入真实馆藏成绩。

* 主据八例全对，四例中全部找到了限制，另四例均未虚构限制。有两例多选了其他作用。
* 四例无姓名时全部填“作者”，四例有姓名时全部填“无”。本应留空和本应写出原词的两个条件都未通过。八例的整套字段没有一例完全正确，均未产生可连线的解释。
* 这个诊断没有经过向量检索、WeKnora 排序或跨书选择，至少暴露了一个独立的本机抽取问题。只有一种句式、一个虚构人名，无法推断全馆错误比例，也不能解释此前观点检索的全部失分。

## 勘误前先查牵涉哪些稿件

[影响预览](../../api/catalog/services/retrieval/correction_impact.py)只接受在当前授权范围、文件和修订中核对过的原文，逐页按左闭右开区间计算。首先查引文字面重合，单列直接用到和只经关联发言用到的稿件。然后查引用的技术锚点及空白处的页校验失效会扩大到哪些稿件，最后单列整页撤回。草稿按 ID 去重，各层不相加。换版本后须重新核对，不自动平移旧指针。

[58 版只读试验](../../evals/weknora/d2_impact_mac.py)使用已有的 2,260 条发言与词义工作稿，和本步 33 个问题分别计数。从签名包逐版选一份工作稿，实际返回 319 个显示区间。对全部 7,803 个不同引据与逐条遍历结果比较，一致。71 处跨页，143 处关联多稿，945 处在定位依据失效时范围扩大，1,309 处在整页撤回时进一步扩大。这批未遇到仅通过关联发言受影响的条目，该分支另设人工构造测试。

在每版选择一处，分别按引据、相关定位、整页做三次内存撤回，共 174 次重建，三种条件各隐藏 58、123、138 条次。未涉及的稿件保持相同，恢复后与原始记录相同。另拒绝 4 个越权或过期请求。58 次包内查询 P50 / P95 为 76 / 162 毫秒。这里只预测待复核范围，未写正式勘误或更改任何笔记。

## 顺读与资源

全馆 57 部 58 版已完成隔离 Standard 的 150,562 个检索窗口回读。以下是另一套用于顺读的统计，不能相加。先行四部新增 40 个本机回答、646 句。累计已初判 3,221 / 351,208 句，已绑定 214 / 23,875 个回答，余 23,661 组。按旧遍历窗口去重，234 个完整、4 个部分、26,178 个未读、1 个无可判句。28 个目录直属区间完成遍历，不能折算为已核读章节数。合格深读检索增量为零。

[d2_ordered_verify.py](../../evals/weknora/d2_ordered_verify.py)从最早的 90 份记录恢复后续 124 份回答，在内存中逐一撤回和重放。37 个不同进度、58 版和最终 214 组对应一致。这是模拟进程在写完回答、登记进度前退出，未对真机断电。

|本机 stl-corpus-qwen35-9b|调用|输入词元|输出词元|服务累计秒|
|---|---:|---:|---:|---:|
|顺读|40|30,384|4,871|286.521|
|首版截断|1|1,045|610|31.609|
|问题工作稿|33|36,202|8,029|447.746|
|独立控制|8|2,036|1,832|91.011|
|本步含失败合计|82|69,667|15,342|856.887|

低优先级串行运行，最多四次推理一批。采样见内存压力 1 和 2，未见 4 或未知，结束后本地模型已释放。服务累计时间不含启动和复核等待。没有把 85,009 词元折算成迁移后的净内存或馆员节省工时。现网组件均保留。

## 运行台与检查结果

见[管理入口](../../apps/stl-operations-macos/README.md)、[问题工作稿](../../apps/stl-operations-macos/inquiry_desk.py)、[原文影响预览](../../apps/stl-operations-macos/proof_desk.py)。只读业务检查用已有的 STL 两个测试身份，未创建会话或写正式数据。候选均未安装，没有替换现用程序。原生 Vue 仍负责通用管理。

* 第一份签名候选 inquiry-app-s2abkgyj 通过 58 版影响预览。首次问题工作稿测试按相邻页与显示标签拼接，误把不同引据当成跨页引文而失败。保留该包。修正后每个原文片段带证据标识和分段序号，筛选严格限制在同一引据内。两份包的勘误处理、校验、投影和原有业务入口五个文件逐字节一致。
* 最终候选 inquiry-app-2lldk4bn/书库运行台-问题工作稿.app 通过 codesign --verify --strict，主程序 SHA256 affed1dda3f43459ab31d966683e309750ace2a94e7725ed30879a5336b6e10d。[包内核读](../../evals/weknora/d2_inquiry_mac.py)逐一检查 33 问、两版并列 21 问、原文和拟问筛选。共核回 1,442 片次，含重复展示。四版各一处真实跨页筛选通过，另有一次同标签但不同引据的拼接未命中。越权、范围、凭据摘要、翻页与版本等 16 项拒绝检查通过。23 次正常包内调用 P50 / P95 为 174 / 208 毫秒。
* [原入口回归](../../evals/weknora/d2_proof_desk.py)覆盖 58 版、60 份工作稿、100 条原页链接，另有 8 项拒绝。P50 / P95 为 87.4 / 156.5 毫秒。以上不含操作员实际点击、窗口登录和浏览器渲染时间。
* [问题测试](../../api/tests/test_chapter_inquiry.py)与[勘误测试](../../api/tests/test_correction_impact.py)加入上一轮 730 项范围。补测关联发言时误删测试所需的 deepcopy 导入，复原后用 SQLite 隔离库启用迁移，747 项通过，80 条警告，42.43 秒。以下列出从 api 目录运行的定向范围，使用原有本机 Python 和压力监控，禁用 pytest 缓存、生产数据库和外部队列。不要在生产环境直接执行。

```text
tests/test_chapter_inquiry.py
tests/test_correction_impact.py
tests/test_argument_transitions.py
tests/test_definition_reading.py
tests/test_reading_progress.py
tests/test_chapter_sequence.py
tests/test_report_backlinks.py
tests/test_reported_passages.py
tests/test_report_origin.py
tests/test_continuous_reading.py
tests/test_window_backlinks.py
tests/test_comparison_reading.py
tests/test_chapter_routes.py
tests/test_argument_return.py
tests/test_chapter_reading.py
tests/test_reading_ledger.py
tests/test_circulation.py
tests/test_edition_question.py
tests/test_edition_search.py
tests/test_edition_links.py
tests/test_edition_proofs.py
tests/test_edition_live.py
tests/test_edition_bundle.py
tests/test_wording_passages.py
tests/test_dense_readings.py
tests/test_unseen_diagnosis.py
tests/test_wiki_passages.py
tests/test_argument_reading.py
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
../apps/stl-operations-macos/tests/weknora_control_test.py -c pytest.ini
```

## 回执与安全恢复

私有目录 ~/.local/share/stl/weknora-standard/d2-20261225。原书、题面、推理回答、日志、登录信息和安装包均不写入仓库。下表列文件 SHA256，最近进度一行是存档键。

|位置|校验值|
|---|---|
|ordered.status.jsonl 本步结束 37 条|d208828ff0a72a0e1467da465f81b3c5239fa164af4affc2de4901d27900699e|
|最近累计进度|54c0c1fef12e99c44a8d3009a1b0a9b16f4e80f304b0b7ef28518a5cba77652e|
|ordered-queue-1/recovery-1798177477968030000.json|486af8d9ed184b9ccc8aaa070df68269d792907282b4138f192ba83feed88b41|
|inquiry-1/plan.json|fcb5e0fc63002e2755025ce937996a0b2a0c27cac12c92797866f7df94d9fe78|
|inquiry-1/halt.json|3837374905aa5399f119a83bcca1a695580f598dda5f251be8a7592394af2b64|
|inquiry-2/plan.json|de7bb02adb41af5c2c22cf55cb28a988d6c562f469fc79d9a4a8a3ed963867c4|
|inquiry-2/answers.json|b725dd4527d33026a94c0f4935cb02d745ceb11bf92a68c9dcb9f381c48c7fa5|
|inquiry-2/audit.json|f05dfbbb1bf4f74aaa35ad8cf19aa98d6fc40df7f90d994d01073777ef3bd597|
|inquiry-2/control.json|fbf504f0bcce3456f1a2ad624b0148b73dfb7967c65b4dc0f5107af6608447ba|
|inquiry-2/control-results.json|fd685d068ef8f9a5b62f4a9880abc0eb52ace0863dffba1e0efe52a2d7f8be43|
|impact-check-1798177503979684000.json|b88f02fbccf0573acce0ad1bdeeebadf09fd0f875ec356222bf4f0e68cbd65d3|
|inquiry-check-1798177633948248000.json|6121e5d84fa02d5811350fbbfdcc127ad01a7d064cb7d5c8f9d03b0b2a3a9e24|
|wiki-test-MartuwHI|d57226661f7415011cea9a52ab659207f2716f62b6982da901ce835d29f89bc0|

1. 读运行台指令和最近进度。人工暂停、内存压力 4 或读数未知时先停并记录。按 [顺读恢复](ORDERED_READING.md)先无推理复核，执行 d2_ordered_verify.py 传入最新存档键。推进须用当前进度和显式批次上限。保留旧记录。原记录的 214 组已包含所有先前批次。
2. 原始封存顺序为 d2_inquiry.py、d2_inquiry.py PLAN --batches 9、d2_inquiry_audit.py PLAN ANSWERS、d2_inquiry_control.py、d2_inquiry_control.py CONTROL --batches 2。PLAN、ANSWERS、CONTROL 对应第二版 plan.json、answers.json、control.json 摘要。核对已有结果用封存键与默认零新调用，不重新出题或改写原计划。不同协议需新目录和独立材料。包内验证将 ST 指向候选 Contents/Resources，包内程序和 api 优先于源目录。
3. 恢复用 restore-1798137118804707000 中的历史清单在独立副本复原至 47a9bc5bffab98ea7307188111499e54fabad24e，再核验 manifest-inquiry.json 和 d2-inquiry.patch 后应用。无数据库迁移，停用候选即可沿用原程序。用户工作树、暂存区和数据均保留。

## 未过项

先解决发言者和转述范围，再验证限定、反例及远距论证。用独立研究者的新理论问题、多个可接受出处与匿名人工评议核对实际帮助。原八批均已开封，1,377 项匿名材料还没有人工评分。不能把这批工作稿放入检索后再用原问题验收。待补齐全馆深读、跨书与版本关系、原生 Wiki 真实事件局部更新及恢复、Mac 和原生 Vue 登录操作、同等质量的馆员工时，以及停止重复组件后的整机净开销。没有证据支持切换主检索或撤掉旧服务。
