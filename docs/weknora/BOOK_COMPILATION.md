# 第五十四步　从整本书接续到指定一章

2026-12-26。沿用[产品和学术编纂规范](D2.md)、[连续顺读](ORDERED_READING.md)、[章与子节](CHAPTER_THREADS.md)、[补齐相邻句](CONTEXT_REREAD.md)。本轮核回 58 版的原有回答，加入自动选择待处理范围和接续两遍阅读的程序。没有新模型调用，尚未验收整本书的学术编纂。

## 全馆账目

按封存的 58 个版本、57 部作品和当时的正文修订核对，覆盖 26,417 个阅读窗口。检索的 150,562 个原文窗口另计。每版仅按本版原文句子计一次。历史窗口、相邻语境、机器释义和重复使用同一句均不增加覆盖量。

|逐句状态|句数|
|---|---:|
|仍需初读|341,916|
|已初读，仍需二读|9,066|
|已有二读回答|226|
|合计|351,208|

初读累计 9,292 句。二读 226 句中，195 句有待核提案引用，1 句仅作语境初判，29 句待补读，1 句原文异常。共 197 份工作稿，另有 11 项未通过结构或引据检查，7 次回答有待查说明。提案数量与原句数量没有一一对应关系。

1,654 个直接目录区间按原有归属合为 1,235 组。1,179 组还有句子待初读，54 组初读走完仍有句子待二读，2 组走完二读仍待核。这些分组包含未归组正文、章外文字和暂定分界。893 组标作章，其中 31 组满足现有整章连读条件，只有 2 组完成两遍机器阅读。标题、发言、论断、反证及章节边界仍待独立判断。

第 4 版根 8 含区间 8、9，共 158 句，初读齐全，二读 33 句、36 份工作稿，余 125 句。零调用重放找回 10 份回答、6 次既有截断和 1 份预先拆分记录。重放前后全馆摘要相同。

## 工程和管理行为

* [逐句核算](../../api/catalog/services/research/book_compilation.py)将正文修订、章节归属、初读请求、回答摘要和二读范围对应起来。每个区间保留尚未初读与已初读待二读的原句位置。重叠、跨出父请求、遗漏原稿或错修订会被拒绝。已完成的句子不能用累计数推算位置。
* [执行程序](../../evals/weknora/books/compile_book.py)按当前授权、书目和稳定目录选择。一版一次最多推进一组。未点名章节时按书内顺序选首个未走完的组，指定根时只进入该组和目录明确归属的子节。章外文字也可处理。缺页或结构疑点仍会阻止整章认定。复用既有初读、二读、过长拆分、单句重试和本机压力保护。本批最多四次新调用，两遍共用限额。模型输入仍然由授权原句生成，不引用相邻稿件的机器解释。
* 旧顺读脚本会逐请求扫描缓存，单独登记新进度不足以保护原有试验。[隔离回执](../../api/catalog/services/research/compilation_receipts.py)复用原有归档及写锁，读取旧回答，新回答和拆分凭据使用独立存储编号。按请求与回答双重核验，发现不同回答冲突时拒绝混用。更新只追加本分支的回执，保留原生顺读进度、已封存检索试验、Wiki 与已有待审稿。
* 运行台源码在“核对章题 → 章题与区间”选择一版或两版，输入 `#全书`，可在空格后加章题。显示全书三种句数、各直接区间的初读和二读情况、章内合计和下一处原句。保留原来的普通查询、权限和原页链接。[目录入口](../../apps/stl-operations-macos/chapter_catalog.py)及[重开与显示](../../apps/stl-operations-macos/ordered_desk.py)均只读。没有新增网页入口或安装应用。

## 验收记录

* 全馆编纂记录 `37b36b5bb9a1bd73a5abe3cfcad4d2d024d5ecaae29cf8bd88a02563706b8f3f`，原顺读检查点 `14cd956af8c8e49409da8655ce674e2d569aff9dbdcbd4ba160b5ed68cc08cc9` 保持原值。独立进程复查了各版回执、代码摘要、[学者题封存](SCHOLAR_TRIAL.md)、[Wiki 接续](WORKSHEET_RESTART.md)和[补读计划](CONTEXT_REREAD.md)。
* [运行台验证](../../evals/weknora/books/verify_book.py)在只读 PostgreSQL 环境下用现有测试管理员调用本机 researchDesk，按每版的初读回答及二读起止另算逐句集合，核对显示和原页。58 版、1,654 个区间、3,576 个位置，72 个区间定位了最早待二读句。普通读者、重复选版、三版、夹带写入决定均拒绝。逐版单次调用计时，含权限和重开校验，P50 为 550 毫秒、P95 为 1,070 毫秒。该延迟仅指本机后端打开逐版进度，不能用于说明网页检索速度或馆员工时。未测实际点击、安装版和在线模型。最终验证 `1c5218f8b61fc19e752e8ecba1cab7d19d0acaec7edef727fed05c891750394d`。先前存储改造前的同批验证不累计。
* 单元及回归测试 186 项通过。构造回答模拟第三次保存后中断，先零调用核回，再只补一次请求。旧扫描不可见新回答，原本未选择的另一章未变化。初次模拟用了两个不同模型标识，原有校验正确拒绝。已将两遍测试统一到同一构造模型，未改正式校验。日志 SHA256 为 `eb98c54b757348cdedc1fbf2aad4c9e0e4dec7bfa5c1362a61fff2565360fcd2`。

## 恢复及限制

工作树根目录使用既有本机只读环境，P 为原生 venv 解释器，PYTHONPATH 包含 evals/weknora、api 和本机隔离根。以下按顺序执行，退出码均为 0。验证程序按每四版检查并暂停，使用既有回执时按摘要核回。

```sh
nice -n 15 "$P" -u evals/weknora/books/compile_book.py
nice -n 15 "$P" -u evals/weknora/books/compile_book.py --book 4 --root 8 --batches 0 --after 37b36b5bb9a1bd73a5abe3cfcad4d2d024d5ecaae29cf8bd88a02563706b8f3f
nice -n 15 "$P" -u evals/weknora/books/verify_book.py
```

在 api 目录以 TrialGuard 监测，使用 SQLite 内存库及单线程运行，退出码 0。

```sh
"$P" -m pytest --tb=short --nomigrations -p no:cacheprovider -o addopts= -o tmp_path_retention_policy=all -c pytest.ini -q tests/test_book_compilation.py tests/test_chapter_threads.py tests/test_chapter_passages.py tests/test_chapter_sequence.py tests/test_context_reread.py tests/test_reading_context.py tests/test_ordered_compilation.py tests/test_ordered_review.py tests/test_ordered_routes.py tests/test_ordered_wiki.py tests/test_continuous_reading.py tests/test_reading_progress.py tests/test_reading_dependencies.py tests/test_reading_routes.py
```

18:56:35 压力 2，交换 12,876.19 MiB，七项隔离服务停止，已加载本地模型 0。接续先查操作者、进程、压力、交换、服务和模型。压力 4、未知或人工暂停即停，单次交换增长达 1 GiB 暂停。先用本分支的零批次命令核回原范围。条件允许时用最新全馆摘要替换 --after，--batches 改为 1 才能进入既有在线空闲检查。每批后核回，勿将新分支摘要传给旧流程。没有启用常驻调度或切换生产。

下一步需实际推进目标章 125 句及其他章节，在独立审核中判断前后论证是否一致，单列缺页、结构异常、生成不完整与争议。自动生成的新记录保留在试验分支，仍需在不破坏封存研究的条件下验收对整章工作稿、知识关系与 Wiki 的增量采用。
