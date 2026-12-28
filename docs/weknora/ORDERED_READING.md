# 全馆连续顺读、断点与词义对读

2026-12-25，第二十三步。沿用 [D2 产品和编纂要求](D2.md)、[前一步章节论证](CHAPTER_SEQUENCE.md)、[书架与原文窗口](SHELF_LIVE.md)。基线 85782ef4ac03c9950b1763dd75c96fb4e2f68e39 加其后本地工作，分支 codex/weknora-standard-20261224。今日新增部分在本机隔离环境内运行，STL 数据库只读，保留全部历史，未改变网页、上游、安装版、权限或线上服务。

## 为什么要重算进度

前一步的每次选区从原来 48 个已遍历窗口出发。两个选区碰到同一页或相同语境时，相加会把已读的文字算两次。大窗口可能只读完前几句。另一方面，一句原文可能同时属于几处下载、引用和检索结果。不能用回答次数、窗口总数或产生的卡片数代表学术积累。

[顺读计划](../../api/catalog/services/retrieval/reading_queue.py)按版本取当前校订页和目录，核对修订、空白位置、父子节、完整文字覆盖、句段顺序和正文字符区间。原有分句、重组后的句子与模型的处理范围分别记账。只保存定位、次序、计数和摘要。每版独立保存，可以从已成的同版本继续准备。模型、版本、正文、问法、上下文、段落边界或输出约束发生变化时，任务或回答必须重新核对。原件和旧引用保留。

[真实馆藏核对](../../evals/weknora/d2_ordered_shelf.py)逐一打开 58 版。26,417 个顺读窗口、1,654 个直接区间、384,773 个旧句段重新整理为 351,208 句。18,822 句跨页，17,651 句跨窗口，两项会重叠。共 23,875 组模型输入。仍保留原分句的 400 字上限，跨页相邻不代表语义连贯。空白页和不同标题之间不自动续接。以上是可复核的全馆处理计划，不能折算为通读或准确率。检索的 150,562 个就绪窗口另计。

## 怎样从上次的原句继续

* [进度投影](../../api/catalog/services/retrieval/reading_progress.py)逐个列出某个窗口正文需要的回答。上下文只供辅助，不计入完成。已读窗口取原有记录与回答齐全窗口的并集，其余为部分遍历、未遍历或无可判句。旧记录在连续分句口径下可能仍有待处理的文字。所有机器初判进入待核，未授予新的检索或发布资格。
* [本机执行程序](../../evals/weknora/d2_ordered_read.py)复用原模型和原有私有 Archive 的写入锁、逐回答存档、暂停、取消、低内存保护与使用量统计。一次只处理一个请求。按版本轮流分配额度，分配后集中处理每版，避免在内存中同时保存多部书的正文。优先从各版第一处缺少回答的原句沿原书顺序继续。每四次新调用和换书时保存一次累计结果。断点由每版的原件、已绑定的回答及物理进度组成，生成新快照后再追加记录。保留上一份。
* 进程重开时，逐份验证已完成的回答及输入。只写完回答、尚未登记进度的部分重新回切后归入当前批次。若旧回执缺失、被替换、修订或范围变化，拒绝继续沿用旧进度。默认重验不推理。发起新的推理须指定刚核对过的进度摘要和小批次上限。目前在冻结的 58 版范围内试验。修订变化会保守中止该批，尚未完成新旧版本的自动局部改算。
* [恢复和撤回检查](../../evals/weknora/d2_ordered_verify.py)逐批检查原回答保留和统计一致性。只在验证进程里将进度指针读作初始值，保留后来存下的回答，从实际修订重新绑定。按与投影相反的方向，从回答回查它覆盖的窗口，检查下一轮所有待办无遗漏、无重复。逐条模拟撤回新增回答，查证受影响的句数、窗口和恢复后的完全一致性。此试验不模拟磁盘故障，也不写入原生 Wiki。

## 全馆核账及四版实读

重建前核对 90 份历史回答、1,493 句。原有 107 个已遍历窗口没有重复增加。以四部先行版按原书次序补前部缺口，每版先各取一次，再各取 16 次，共新增 68 次本地推理。第一批后 110 个窗口已遍历、2 个部分遍历。下一进程从已有 94 份回答恢复。结束时有 158 份有效回答，尚缺 23,717 组。

|版序|顺读窗口|已遍历待核|已读一部分|连续分句回答|已初判的原句|原句初判齐全的直接区间|
|---|---:|---:|---:|---:|---:|---:|
|2|320|42|1|37|567|2|
|4|383|38|1|32|423|4|
|35|229|57|0|56|922|4|
|46|2,303|42|1|33|428|9|
|四版合计|3,235|179|3|158|2,340|19|

* 全馆口径 26,417 个窗口。连续分句回答齐全的 170 个，旧记录 107 个，重合 98 个。去重后 179 个已遍历，另 3 个部分遍历、26,234 个未遍历、1 个无可判句。已遍历窗口涉及 2,650 个旧句段。新增 847 句机器初判，合计 2,340 / 351,208。初判齐全的 19 个直接区间不折算为完整章节。没有新增合格深读检索成果。
* 共核对 21 个不同的累计快照。只给验证器最早的进度和实际存档，后续 68 份回答全部找回，没有重复模型调用。逐一在内存撤回再复原这 68 份新回答，重建结果与最后快照一致。下一批待办 23,717 组的精确集合和唯一性通过核验。未模拟操作系统断电、在途推理被终止或原站数据库回滚。
* 本次 stl-corpus-qwen35-9b 日志合计 68 次，输入 51,360、生成 6,081，共 57,441 词元。服务调用合计 466.345 秒，包含前四份 15.258 秒、另 64 份 451.087 秒。前置检查、冷却和回读另计。采样仅见压力级别 1 或 2，未触发暂停，结束后模型已释放。只测了四书的有限部分。用量不能乘以全馆数量作完工承诺，也不能替代系统换用后的净资源对照。
* 末尾再次执行无参数的默认回验。158 个回答全部重绑，无新增模型调用、补入或重复计数，累计快照与 21 条进度记录的摘要保持不变。新增的 --resume 便捷选项还没有另开推理批次验证。

## 如何在原有书库运行台核查

[运行台说明](../../apps/stl-operations-macos/README.md)、[章节入口](../../apps/stl-operations-macos/chapter_catalog.py)、[本机核验](../../apps/stl-operations-macos/ordered_desk.py)。原有技术管理窗口按最近快照显示全馆顺读进度。正文只在有运行管理和证据查看权限的账号选定当前可访问版本后读取，返回前重新获取账号及版本范围。旧安装版保留。未作新的登录或身份映射。

* 在“馆藏与学术编纂 → 顺读 → 核对章题 → 章题与区间”选一版或两版。核对当前库内每一处的原文、版次和章节路径。按连续原句列出上次读到的地方、下一处缺少回答的文字及其 PDF 页。部分遍历另计。跨页证据可逐页打开，原始字符位置在核读卡上。
* “词义对读”用[词义核读规则](../../api/catalog/services/retrieval/definition_reading.py)提取带引号的解释、明确命名和部分“所谓”句型。复用原词、跨页证据、相邻语境、Notebook、ResearchLinks、私有 Markdown 块和撤回依赖。输入词形可筛选，留空核对选定范围内的所有结果。只按写法归组，保留否定和异议，不自动合并概念，不推断作者赞同、思想影响和说话人。不把机器释义用于新一轮取证。
* 这套规则会漏掉无提示的解释、跨句定义、部分外语与不同译名，也可能收录修辞性命名、例子、目录或 OCR 异常。没有规则命中时仍保留完整原文索引和模型阅读计划。对读是授权范围内按需重建的工作视图，尚未形成编辑确认的词表或馆方正式 Wiki。

## 从签名候选包实际读到了什么

本机独立包通过严格签名检查。用只读数据库、当前有效的测试管理员和测试读者，确认执行的模块来自包内，未用开发目录冒充包内结果。

|测试|范围与结果|单版处理时间中位 / P95 / 最长|两版处理时间|
|---|---|---|---:|
|章题与续读位置|58 版、1,654 个区间，3,490 处原页链接，含 1,635 个下一句位置、22 个已读边界。两版合并与各自结果的并集一致|459 / 963 / 2,381 ms|1,551 ms|
|词义对读|58 版、1,508 条线索，7,784 次原文与修订链接核对，含相邻语境和重复原词。两版筛词命中 2 条，与各自限定范围合并一致|352 / 671 / 1,620 ms|1,955 ms|

* 1,508 条中，205 条为带引号词形后的解释提示，214 条为“所谓”等句式，1,089 条为命名。1,415 种写法中，54 种在同一版重复出现，32 种在不同版出现。两者可能交叉。90 条原句跨页，其中 2 条的原词本身跨页。1,438 条在本句或邻句有否定、转述、说话人等提示，需结合原文辨认。结果中可以包含普通称呼、被批评的用法、例子甚至断句错误，不能由此报告理论概念数或学术关系准确率。
* 在内存中按版撤去全部 1,508 处原词依据，1,508 个对应工作块失效，恢复后依赖图一致。每版另选一项生成私有 Markdown 块并核对反链。未向外发送，未改正文、编辑文章或实际 Wiki。两组操作各拒绝 10 个异常请求，覆盖普通读者、越范围、重复选择、参数错配、校验失败、模拟访问范围变化和模拟账号权限变化。
* 时间来自单次逐版的管理数据查询，用同一 Mac 串行执行。上述测试未连接实际登录窗口，没有测签名应用交互总耗时、原生 Vue 端操作、同质量下馆员工时或正式替换后资源净变化。原网页保持冻结。

## 复核与恢复

本地资料只存在 ~/.local/share/stl/weknora-standard/d2-20261225。脚本都在 source/stl-weknora 工作树下运行，沿用[同题对照](COMPARISON.md)末尾的 ST、ROOT、NAT、P、DEST 和 PYTHONPATH。执行前先检查运行台控制、模型驻留、内存压力及进程。单路低优先级运行。压力 4、未知或人工暂停即停并记录，避免硬跑。模型每四次新请求前重新检查，五次采样均为 1 或 2、其中至少两次为 1，且没有其他模型及隔离服务争用才启动。

1. 先核验私有目录及正文范围。下列命令依次检查全馆计划、当前回执、模拟较旧快照。前两条会核对或补齐本机缓存和进度文件，不触发新模型推理。最后一条需要当前最新进度摘要，写独立核验报告。表中的摘要为本轮时点值。
2. 正常续读命令为 `nice -n 15 "$P" evals/weknora/d2_ordered_read.py --resume --batches 1`，每批最多 4 次，限额可以调小或调大，单次最多 24 批。默认先行四版。指定其他版本时用 `--books` 和冻结的版序。若必须限定到某个确切进度点，用 `--after` 和进度摘要代替 `--resume`。本次先在初始快照用 --after 运行 1 批，然后在第一批末尾的快照用 --after 运行 16 批。只需验证时不要另行推理。该工具由前台明确启动，不常驻，运行台允许续读并不会自行拉起后台进程。
3. 运行台签名候选的复验分别调用[章节断点](../../evals/weknora/d2_ordered_mac.py)及[词义对读](../../evals/weknora/d2_usage_mac.py)。逐项检查，错误或暂停时停下。保留所有已有回执。

```sh
nice -n 15 "$P" evals/weknora/d2_ordered_shelf.py
nice -n 15 "$P" evals/weknora/d2_ordered_read.py
nice -n 15 "$P" evals/weknora/d2_ordered_verify.py ae6a9c5190104ba14152f6c8ba9560c885175d6c13e6b34c7ba870946eadd72e
```

```sh
(
  src="$ST"
  export ST="$DEST/ordered-app-8prn1vlx/书库运行台-连续顺读.app/Contents/Resources"
  export PYTHONPATH="$ST:$ST/api:$ROOT:$src/evals/weknora"
  export CHECKPOINT=ae6a9c5190104ba14152f6c8ba9560c885175d6c13e6b34c7ba870946eadd72e
  nice -n 15 "$P" "$src/evals/weknora/d2_ordered_mac.py" &&
  nice -n 15 "$P" "$src/evals/weknora/d2_usage_mac.py"
)
```

|本地回执或对象|核对值|
|---|---|
|ordered-queue-1/shelf.json，SHA256|226c5635139486eb98b5710eb77bde98e2c94f309afab839e7c8ff11092bf5c7|
|初始进度对象摘要|9cd920e40548b3c52c0ee701c9db28572719f3f148c491973cbb4a7856afdc52|
|首批后的对象摘要|41f143ca7cc90311e9f101748ea8e810fee41dee4b94f43aa5f69ca07a19d719|
|最后进度对象摘要|ae6a9c5190104ba14152f6c8ba9560c885175d6c13e6b34c7ba870946eadd72e|
|ordered.status.jsonl，当时前 9,976 字节 SHA256|8d9a01976cbce9452a245d225934decb7b940f400cc2457dc39faf35e3d9dfaf|
|ordered-queue-1/recovery-1798174681850344000.json，SHA256|9603204cb711c24643e034c4a7a36647729648098211400f8673efca2ece97ff|
|ordered-app-8prn1vlx/书库运行台-连续顺读.app 主程序 SHA256|4bf781f29b521392319ef9b09d31a083a11e59e6754fa960c7178fef1ff284fb|
|ordered-mac-1798174799552271000.json，SHA256|1ce23afd33643e349bf8ef46d21df4e065383ccedd73e1e3d7b5b53f02955fb6|
|usage-mac-1798174853853692000.json，SHA256|5f163b21a969291bffcf042e85587a1d945583880783d181c4c4b6147698b924|
|wiki-test-m4i82IZq，SHA256|3816a1ce6ca38c8b6343ef90b7c31715ede3e607e8391c4b4d508facaee0e98a|

新增 [顺读进度测试](../../api/tests/test_reading_progress.py) 和 [词义核读测试](../../api/tests/test_definition_reading.py)，先以不加载迁移的隔离环境运行 23 项，通过。随后在完整迁移的内存 SQLite 环境执行 719 项定向回归，退出码 0，80 条警告。包含公开知识、出处、阅读、检索、权限、Wiki 与运行台控制。全站回归仍待另验。原生本机读者授权检查另见上文。为复现本次选择，在同一本机 Python 环境中切到 api 目录。先检查压力及暂停状态，按守卫逐项检查，使用隔离配置，临时目录单独保留，停用缓存插件和默认附加选项。对应的用例选择如下。

```sh
DATABASE_URL='sqlite:///:memory:' CACHE_URL='' REDIS_URL='redis://127.0.0.1:1/0' \
  nice -n 15 "$P" -m pytest -p no:cacheprovider -o tmp_path_retention_policy=all -o addopts= -q --tb=short \
    tests/test_definition_reading.py tests/test_reading_progress.py \
    tests/test_chapter_sequence.py tests/test_report_backlinks.py \
    tests/test_reported_passages.py tests/test_report_origin.py \
    tests/test_continuous_reading.py tests/test_window_backlinks.py \
    tests/test_comparison_reading.py tests/test_chapter_routes.py \
    tests/test_argument_return.py tests/test_chapter_reading.py \
    tests/test_reading_ledger.py tests/test_circulation.py \
    tests/test_edition_question.py tests/test_edition_search.py \
    tests/test_edition_links.py tests/test_edition_proofs.py \
    tests/test_edition_live.py tests/test_edition_bundle.py \
    tests/test_wording_passages.py tests/test_dense_readings.py \
    tests/test_unseen_diagnosis.py tests/test_wiki_passages.py \
    tests/test_argument_reading.py tests/test_wiki_dependency_visibility.py \
    tests/test_public_knowledge_control_v303.py tests/test_knowledge_growth_read_model_v302.py \
    tests/test_knowledge_studio_convergence_v302.py tests/test_knowledge_matrix_v231.py \
    tests/test_knowledge_preview_version_20261023.py tests/test_knowledge_studio_v300.py \
    tests/test_report_wiki.py tests/test_speaker_choice.py \
    tests/test_source_reading.py tests/test_scholarly_context.py \
    tests/test_academic_review.py tests/test_knowledge_core.py \
    tests/test_social_semantics.py tests/test_knowledge_publication_review_20261023.py \
    tests/test_knowledge_history_20261023.py tests/test_knowledge_publish_owner_20261023.py \
    tests/test_public_knowledge_core_consumers_v301.py tests/test_academic_reading.py \
    tests/test_weknora_theory.py tests/test_weknora_matched_shelf.py \
    tests/test_weknora_research_tasks.py tests/test_mac_retrieval_budget_20261117.py \
    tests/test_mac_social_candidate_20261117.py tests/test_weknora_compilation_trial.py \
    tests/test_weknora_stack.py tests/test_weknora_evidence_bench.py \
    tests/test_weknora_pair_control.py tests/test_weknora_conditions.py \
    tests/test_weknora_experience.py tests/test_weknora_edition.py \
    tests/test_weknora_phase2.py tests/test_weknora_standard.py \
    ../apps/stl-operations-macos/tests/weknora_control_test.py -c \
    pytest.ini
```

回退沿用 restore-1798137118804707000 目录。在独立副本按前序清单恢复至 847cb8bad94faf3876b7274820cf0d67825ca96b，即上步结果。此步为 manifest-ordered.json 和 d2-ordered.patch。核对摘要后在副本应用，保留所有历史回执及用户未提交工作。停用本轮独立包可继续用原安装版。没有数据库迁移和生产流量切换。

## 下一步优先事项

1. 继续四部著作按章补齐前后文，处理无文字页、缺失注释、长引语和作者以外的声音。展开剩余 54 版前先用独立样本测分句功能初判的代价和准确度。不能用机械遍历代替学术阅读。
2. 词义对读要检验哪些属于作者正式定义，哪些是他人的说法或例子。用核过的原词和两侧语境复查前一步未定的 8 对关系，保留没有联系和缺证的可能。工作块目前按需生成。要验证后续对读、纠错和正式编纂的实际收益，再决定如何复用。
3. 8 批旧题和 1,377 份待评材料按前次记录保留。需要独立理论问题、人工评议、A 至 D2 同范围对照、局部更新和正式 Wiki 撤回恢复、原生 Vue 及 Mac 登录窗口实操、净资源与同质量管理工时。生产仍暂缓。
