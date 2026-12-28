# WeKnora 中文原文独立试验

[学者问题回归集](questions/README.md)保留五轮已曝光题面与平行问法、逐文件校验摘要和第五轮评阅要求、题目与答案的使用边界。

本机最新[全馆研究任务](../../docs/weknora/RESEARCH_TASKS.md)分别使用 `research_tasks.py` 核对当前范围及跨版本原文、`research_matrix.py` 记录完整 STL 调用与机器提名的条件重排、`research_replay.py` 在私有目录重放增量和显式核引。抽检与发现两套分母分开，来源不全时不填补正式组。仅允许在单进程、只读本机试验中使用候选回放。

2026 年 12 月 13 日在 Mac 上取 [Tencent/WeKnora v0.9.1](https://github.com/Tencent/WeKnora/releases/tag/v0.9.1) 的独立源码副本，使用 Go 1.26.12 和 SQLite 内存库。只取三个包及测试依赖，不启动服务，不接 STL 数据、账户、文件、模型或外部推理。测试文件由书库侧提供，使用上游测试包的建库工具，不能放入正式书库运行路径。

## 复现

在独立临时目录解开指定版本源码。将 WEKNORA_TEMP 指向这份可以丢弃的副本，在本仓库根目录执行以下命令。

```bash
test -n "$WEKNORA_TEMP" && test -f "$WEKNORA_TEMP/go.mod" || exit 1
target="$WEKNORA_TEMP/internal/application/repository/retriever/sqlite/stl_local_test.go"
test ! -e "$target" || exit 1
cp evals/weknora/stl_local_test.go "$target"
cd "$WEKNORA_TEMP" || exit 1
go test -count=1 -tags sqlite_fts5 -p 2 -v ./internal/application/repository/retriever/sqlite ./internal/infrastructure/chunker ./internal/application/service/retriever
```

## 结果与边界

- 三包退出码 0。顶层 275 项通过，1 项仅在不含 FTS5 时适用，已跳过。上游最小内存夹具初始化时有 chunks 表缺失的兼容更新日志，未覆盖旧库迁移。编译器另有 Apple 平台 SQLite 扩展接口弃用警告。
- 本地新增合成测试把三页中文拆成 9 段，逐段以 Unicode 码点偏移回切，全部与分段内容一致。三个关键词的首位分别回到预先登记的模拟 PDF 第 18、19、20 页。另一个知识库含相同词的干扰段，限定库后未返回。
- 撤回第一版再写第二版，指定查询新旧两版时，关键词和固定二维向量两路都只返回第二版。向量为手工设定，仅测过滤和删除。
- 版本、页号和起止位置的对应表由试验代码维护。这里没有解析真实 PDF、生成段意或跨书 Wiki，也没有验证真实身份和权限同步、问答归属、模型召回或吞吐。保持独立，不切换书库检索。

## Standard 隔离候选

上面的旧试验保留。2026-12-24 新测固定在上游 v0.9.1，使用真实本机推理及独立 PostgreSQL、Redis、Qdrant，见[结果](../../docs/weknora/RESULTS.md)和[本机复核](../../docs/weknora/RUNBOOK.md)。compare_standard.compare 仅接收已查权、可回源、同一批 public 记录和独立客户端。它不得用于判定学术相关性。sample_mac.py 只读主机。audit_baseline.py 按 ST 所在根目录运行，要求 WK、WM、NAT 环境路径，直接写出当前树的两份清单。重生成时请另用隔离工作树保存原冻结证据。

## 续验复核 · 2026-12-24

见[按阶段记录](../../docs/weknora/PHASE2.md)。本轮不运行 prepare.py、建库、注册、发钥或生产写操作。使用工作树 api 与 evals/weknora 两条模块路径、原生 Python 3.12 虚拟环境和私有试验工作目录。所有继续点仅放本机，不将题目、原文、向量、用户或密钥落入版本库。macOS 只允许压力读数 1 或 2，开始前间隔 5 秒取三次，逐批复核。读数 4 或无法确定时中止，保留原记录。并发为一，设置 BLAS 和 Go 为单线程。

本机可复核目录为 `~/.local/share/stl/weknora-standard/phase2-20261224`。下列函数按需调用，使用前在已有只读环境确认 `SHOW transaction_read_only` 为 on，数据库连接设置 15 秒查询超时和 900 毫秒锁等待上限。不得指向远程 Meili。验收使用新私有目录或相同快照的继续点。计数只取每版最后一行，末行 complete 必须为真，避免重复加总前面的批次。

1. `library_audit.audit(directory,"inventory")` 和 `audit(directory,"verify")` 每批 200 行，`page_coverage(directory)` 从修订页反查，`index_coverage(directory)` 用本机 documents/fetch 每次最多 160 个 ID，读回真实字段和向量，不调用重建。仅作状态对账，无写入。
2. `weknora_import.stage_edition` 只读准备 628 条的试验计划，`reader_roundtrip.run` 测匿名回读。`native/main.go` 使用 go build -p 1 在 v0.9.1 下以 -overlay 将虚拟路径 cmd/stlverify/main.go 指向本文件，并用原试验 standard.mod 和缓存离线构建。收到的每行仅为 manual_projection 返回的可检索字符串的 JSON 编码。`native_preflight.public_batches` 排除已核样书，只处理当前公开就绪记录。该检查不写 WeKnora。
3. `sealed_replay.replay` 以 compass-v5 为 base，原词和 cached=query_vectors.json 分别记录。`fuse_replays` 复用两份已完成的记录。`score` 只在题目完整后才读取 sealed-key 和原始只读 SQLite 快照。`academic_coverage.coverage` 对同一批问题检查 STL 已发布断言与 Wiki 对应的可用原文。`public_scope.run` 仅在独立单进程中检查真实检索前的过滤参数。
4. `review_queue.queue` 为内部诊断生成无答案、无渠道和排名的核页清单。按题号读取原封题。逐项通过 `resolve_for_review` 以有权读者重查现行原页。沿用 evals/semantic_search 的 0 至 3 级规则，独立复核争议项，补充人工找到的漏检。缺判、机器判读、缺核页或无相关证据的题不能传作正式有答案题。评分函数复用 semantic_search_benchmark 的分级得分，只能解释为人工裁定池内表现。正式 Task 2B 仍按原流程独立准备。
5. `resource_cycle.py` 仅用于已经配置的本机隔离作业。先确认原始状态为全停，按 A、B、A 各 6 次采样，退出时再次核对进程及端口。不得对生产服务或用户已启动的试验执行此流程。

本机运行器 guarded.sh 以 nice -n 18 python -B 顺序执行 run.py inventory、run.py verify、pages.py、unresolved.py、stage.py、fast.py、native.py、reader.py、blind.py、dense.py、combined.py、physical.py、scope.py、academic.py、public.py、pool.py 等。压力中断的退出码为 42，任务从匹配的本机继续点恢复。单测为独立临时 SQLite，前一轮大套件不重复计数。

## Standard 整版在线续验

[实际参数、结果与边界](../../docs/weknora/PHASE3.md)和[无正文汇总](../../docs/weknora/phase3-results.json)可离线查看。以下函数不负责登录。仅在持有本次授权的调用进程中传递客户端，禁止把令牌传入命令行或回执。已完成的导入无需重复执行。

1. 在活动 STL 代次的只读连接下确认 public 范围、源文件、当前修订和模型。复核现有隔离库无共享，本机向量与关键词可用，自动摘要、Wiki、图谱关闭，旧文档与旧回执一致。只用已审核的计划和独立回执。单进程调用 weknora_import.import_staged，每批 4 条。将 library_audit.check_pressure 传入 guard，保护失败时记录时间及中断点，停止后续工作。
2. edition_audit.verify_edition 需要原计划、新旧回执、全新的私有副本路径及实际嵌入模型 ID。此次只读重放每批 20 条，目录每页 100。reader_readback 核对每个读者引用。不得用原凭据重新初始化试验环境。
3. edition_probe.prepare、select、vectors 依次检查范围、固定题号和准备查询向量。vector_membership 与 scope_contrast 分开检查可取回性和排除范围。compare 按相同题号分组实测，分别写入新的私有序号日志。summarize 和 paired_hits 在日志上复算，重排的前 20 留空。keyword_diagnostic 仅诊断已知出处。explicit_quotes、confirm_quotes 使用保留原句的成对引号。禁止用这些探针替代盲评。
4. 本次离线回归在 api 目录使用独立 SQLite、无外部缓存和单线程，启动前连续三次间隔 5 秒确认压力为 1 或 2，逐项在 pytest_runtest_setup 前检查。对应测试选择为下列命令，须先准备上述隔离环境和保护钩子。

```sh
python -B -m pytest -p no:cacheprovider -o tmp_path_retention_policy=all -o addopts= --nomigrations -q --tb=short \
  tests/test_weknora_edition.py tests/test_weknora_phase2.py \
  tests/test_weknora_standard.py::test_provider_hook_and_legacy_fallback \
  tests/test_weknora_standard.py::test_incomplete_receipt_never_contacts_provider
```

## Standard 关键词试验复核

见[试验边界与结果](../../docs/weknora/PHASE4.md)。私有运行目录为 `~/.local/share/stl/weknora-standard/phase4-20261224`。原版请求记录 online.jsonl，首轮正文回放 replay.jsonl，采用上游标题格式后的主记录为 title/replay.jsonl。问题、封存定位和运行详情只在本机。已有数据复核无需重新登录、导入或申请存储驱动凭据。

### 排序代码

构建覆盖要求 WeKnora v0.9.1 的 71c32af9273482e0dad013d0e3bea2f4d719516c。复用已核验的 Standard 模块文件、Go 1.26.12、CGo、相同 Jieba 字典及现有 Mac 兼容修补。新建独立输出目录并以单进程编译。全程用本机压力检查保护，4 级中断并记录。以下仅列实际编译和测试参数，路径由当前工作树、隔离服务和私有目录提供。完整服务链接已两次中断，本轮仅使用测试包。

```sh
python -B "$ST/deploy/weknora/keyword/overlay.py" "$WK" "$OUTPUT" --replay
cd "$WK"
GOMAXPROCS=1 GOPROXY=off CGO_ENABLED=1 go test -c -p 1 -mod=readonly \
  -modfile="$LAB/standard.mod" -overlay="$OUTPUT/overlay.json" -vet=off \
  -ldflags="-w -s" -o "$OUTPUT/replay" ./internal/application/repository/retriever/qdrant
JIEBA_DICT_DIR="$LAB/dict" "$OUTPUT/replay" -test.run 'TestSTLWindow|TestSTLKeyword|TestKeywordsRetrieve' -test.v
```

不加 --replay 时覆盖仅包含适配器和单元测试。stlKeyword 默认空值。仅供独立试验构建的链接变量为 `github.com/Tencent/WeKnora/internal/application/repository/retriever/qdrant.stlKeyword`。on 启用限定范围的改动，audit 另输出命中计数和位置。未将该开关写入正式服务。源码摘要不符时停止构建，升级要重新核对范围、窗口、分词、正文前缀、分值和融合顺序。

### 抽题与验收

1. 复用 edition_probe.prepare 和 select。排除上轮 40 条抽样所在页和历史命中的目标页。pick.py 在本机用 jieba.dict.utf8 中词性 n、vn、v、a，长度 2 至 4，字典频率不低于 120 的词。候选段至少 180 码点且限一页，词在 2 至 120 段出现。按段内频次、文档频次与词长选 6 个不互相包含的词，按字典序展示。页与段分别按 SHA-256 对固定种子 STL4-20261224-issue01- 拼接页号或文档 ID 排序。不得把已评分题当作下轮独立测试。
2. freeze.py 分别封存题号和目标文档，记录 protocol.json。现有数据集锁定 24 道新题、2 道通过旧摘要与目标核验的题、20 个既有原句。pool-amendment.json 单列开封前的窗口限制。keyword_trial.collect 只取得问题和已授权版本范围，按引擎保存匿名内部 ID 与耗时，独立记录空列表、空值或达到上限。调用方须传入本次限定的进程内客户端、压力检查和来源身份戳。回执、问题集、模型或源码不同不能沿用检查点。
3. keyword_trial.replay 在原版服务停止后用匿名标识映射回当前可读原文，以 `include_title=True` 执行。试验程序只接受进程内管道，运行中不读取答案。keyword_trial.score 先检查全部路线，再验证封题摘要、读取目标。用 prepare_review 建立隐藏检索来源的复核池，wording 仅供事后诊断。title/anonymous-review.json 不含答案和正文，使用已有 review_queue.resolve_for_review 按权限重新定位。禁止把未评分记录解释为零相关或通过。
4. 定向 Python 回归沿用上节的独立 SQLite、测试选择与逐项压力检查。本轮 47 项通过。服务完整链路、真实读者问题、实际耗时及人工评价须另行核验。

## 日常经验问题的配对复核

[试验报告](../../docs/weknora/PHASE5.md)对应本机私有目录 `~/.local/share/stl/weknora-standard/phase5-20261224`。不复制题干、答案、原文、内部标识或登录信息到仓库。新试验须用新目录，现有题已用于评分，不能再算未见题。

1. 用 `design.json` 核对代码和设计摘要，`commitment.json` 核对题集与回执的封存承诺，`supplement.json` 核对仅补候选组。分组键为相同题号加 a 或 b，前者日常表述，后者保留一词。目标是完整包含原始区间的所有有效段落，同一题的两种说法必须共享定位。
2. `keyword_trial.collect` 取得原版实测，`keyword_trial.replay` 对含标题的同一组允许文档运行修改后的 Go 排序。保留 `online.jsonl` 和 `replay.jsonl`。前者包含宽候选诊断，后者不能代替新服务验收。旧结果复核不需要新登录、重算向量或重导文献。
3. [experience_trial.collect](experience_trial.py) 只在独立、只读的 Django 进程使用，不能在应用进程替换函数。每组三题，顺序执行，模型调用前后检查内存。先生成 `arms.jsonl`，再以 `ablate=True` 生成 `diagnostic.jsonl`。题干保持不变，只回放分开的原始通道。按记录内的路由、题号和封存摘要恢复，不跨代次恢复。任何回退、越界或校验失败都必须排查，不能用空命中补足。
4. 已有结果复核时，先核对 `observed.json` 中四个文件的 SHA-256。以相同回执进行 `edition_probe.prepare`。调用 `experience_trial.score(base, stamp, sources)`，其中 stamp 为 commitment.json 的 SHA-256。评分前逐路核对范围和完整性。指标中的 first、top3、top10、top20 是题数，目标排名为零代表未命中。paired 的 left 和 right 表示只有对应一侧命中。
5. 匿名复审清单只生成一次。通过 `review_queue.resolve_for_review` 重新核验访问与当前定位。先判断问题是否与出题材料相符，再独立评相关性、直接回答、发言者与限制条件。若有别的合适原文，单独标注。不得根据人审结论改写既有出题定位。

本次 `stl` 是给定候选的 STL 原编排。`experience` 同时补充有限候选与邻文，`support_only` 保持补充后的候选不变，关闭邻文。测时不含已回放的候选接口和向量化。结果不能直接外推成全馆 P95、生产净占用或学术质量。

## 分句条件试验与社科评测

[评测方法](../../docs/weknora/EVIDENCE_BENCH.md)说明哪些问题可以机械判分、哪些必须人工核实。真实试验位于本机私有目录 `~/.local/share/stl/weknora-standard/phase6-20261224`，原文、查询、定位、回执与逐条标识留在本机，不提交或外发。

- **记录格式**。沿用 keyword_trial 的 key、route、ids、stamp 与 status。题号同一前缀对应同一个原文区间。a 为日常表述，b 为保留一词，c 为同一区间中间 18 个码点的定位对照。完整覆盖区间的重叠段一并列入封存目标。用 SHA-256 验证 commitment.json 指向的设计、题集封条及既有回执。不能把相邻两问当作两次独立抽样。
- **采集**。原版在线日志 online.jsonl，含标题回放 replay.jsonl。在向量还在内存时调用 condition_trial.compare，按身份逐批读取已经校验的当前代次缓存，计算相同问题的穷举点积对照 reference.jsonl。仅保存排序后的标识。该步骤是独立离线对照，生产检索不做全馆穷举。
- **重排**。condition_trial.collect 在独立只读进程中运行。只向实际模型提交当前验证通过的原文，接入点仍为 retrieve_channel。每题轮换首组，保持问题原文和候选上限一致。查询中的分句使用同一批本机编码，无第二次近邻查询。已完成记录从 arms.jsonl 读取。恢复前核对代码、问题、原文、模型、停点记录前缀与当前范围。
- **保护**。使用 pressure_guard.TrialGuard 作为上下文管理器，把它的 check 传给各阶段。启动时三次检测，运行期间每秒采样并在请求前后检查。4 级、读数异常或监测失败都使本进程保持暂停。恢复时由独立进程重新检查。不要在活动服务进程内安装评测用的函数替代。原服务不可用时保留故障状态，不将未知记为未命中。
- **评分与复核**。先核对 observed.json 内四份记录的摘要。调用 condition_trial.checks 和 score 后，再独立生成隐藏出题段和引擎的复审副本。evidence_bench.review_pack 只向新的私有目录写入。复核者需要的文件是 questions.json 与 first-pass.json。不得把含来源指示的运行记录交给复核者。正式判读还须使用现有阅读权限逐条复核原页。
- **复用**。已完成采集时，按当前回执使用 edition_probe.prepare 后运行 condition_trial.score 即可，原版服务不需要重新登录。原句对照不做模型重排。强制给定来源、格式对照和构造案例都不并入主榜。

对测试函数运行独立 SQLite 定向回归时，在既有本机隔离配置中加入 `tests/test_weknora_conditions.py` 与 `tests/test_weknora_evidence_bench.py`。不要在生产数据库上运行测试。

### 本轮调用记录

隔离目录中的程序读取本机配置。业务连接由 readonly.py 设置 PGOPTIONS 只读并检查 transaction_read_only。以下为当时记录，保留第一次的封条、日志和空结果。新的试验使用单独目录和新的题组。**不要在已收齐的目录中重复采集、登录或写入**。

|本机步骤|实际结果|
|---|---|
|封题前的条件试验回归|第一次 60 项通过，一项同分顺序失败。按不同得分连续编号，同分共享名次，修复后 61 项通过|
|bash gate.sh python -B session.py|返回 0。一次正常登录，原版在线和独立向量参照采集，停止隔离服务|
|execution.py 和 replay.py|均返回 0。分别采集 Meili 与 Go 回放|
|rank_run.py|压力触发后暂停，终止本次客户端，返回 143。保留断点，未删除记录|
|nice -n 19 python -B protected.py rank_run.py|重新检查回执、封存摘要、前缀和压力后续跑，返回 0|
|同一保护程序依次执行 grade.py、audit_grade.py、forced.py、format_control.py、all_tests.py、metadata.py|均返回 0。SQLite 回归 68 项通过，5 条 SWIG 弃用警告|
|bash stable.sh|两轮检查均未达到完整服务构建条件，脚本按 43 退出。没有完整改版二进制|
|nice -n 19 python -B specificity.py 和 pairs_check.py|分别经 TrialGuard 保护，返回 0。复查交叉配对，补充 3 项独立测试通过|

交叉配对另见 [pair_control.py](pair_control.py) 和 [test_weknora_pair_control.py](../../api/tests/test_weknora_pair_control.py)。在每个组内按原题号提供整组目标集合与候选集合，多个重叠出处算一次。同一位置不能跨题充当不同情境。其他题的材料不能机械判错。原来 68 项和追加 3 项为两次独立运行。回归限于这批定向用例。

## 同范围交换检索组件

本机记录在 `~/.local/share/stl/weknora-standard/phase7-20261224`。只在独立只读实验进程中使用 [stack_comparison.py](stack_comparison.py) 和 [stack_audit.py](stack_audit.py)。不得在网站进程中替换检索调用。本轮已开封，用于定位差异，不能用作下一次陌生题验收。两个模块不保存提问文本、段落正文或凭据。

1. 固定活动代次、模型、公开修订、范围及现有导入回执。对照以前两轮的封条、问题文件、四份结果摘要和逐条运行标记。按情境区分日常、保留一个原词两组，排除原句对照。提前固定交换组合与主指标。
2. 调用 pinned，检查业务连接处于只读事务。同批不超过三问。本机规范化与向量化结果放入请求缓存。用 local_recall 对照 20 和 100 的上限。记录关键词、附加字段候选和向量标识，保存前检查原文修订、范围、重复和故障。不把之前直接查 Meili 关键词的成绩当作完整 STL 召回。
3. 使用 combine，每次仅选择一个关键词来源和一个向量来源。STL 的附加字段属于关键词一侧。Standard 的关键词用先前同题 Go 改版回放，向量用原版在线结果。两者都取自 Standard 时，直接复用上轮的 stl 记录。其他组合使用 run_arm，轮换先后顺序，保留一次融合与一次重排。原始输入只替换候选传输，后续经过当前读者范围校验、回源、定位。所有试验保留原有 32 个窗口上限。
4. 核对完整记录后再读取定位目标。check_record 要求无降级、无未评分、无截断。如发生故障，保存异常，不能用通过检查的子集代表全部。table 逐题计算得失，budget_profile 只检查截取不同数量后能保住多少指定位置。没有据此对已知题目选择最优参数。
5. group_for_review 将同一修订、锚点、校验值和区间的物理核验合并，每道题仍有独立的判断和工时栏。重新调阅时用 review_queue.resolve_for_review 检查当前权限与页内区间。review_drafts 只调用既有函数在内存构造核页清单并回源核验依赖，不提交 Wiki，也不把候选排名转成待发布的观点。

真实目录保留现有标识、运行记录和未填写的复核材料，仅在本机使用。正常业务请求不依赖这个目录。正式统计只提交汇总。旧实验的回执、题目、答案和审稿状态不变。

本机隔离目录下依次执行的命令如下。均使用现有本机 Python 环境，PGOPTIONS 为只读，模型与检索地址只允许回环。未自动启动 Standard。下列是当时的命令记录，已有结果应优先复用。

|调用|退出状态和结果|
|---|---|
|nice -n 19 python -B trial.py recall|0，本地 128 组候选|
|nice -n 19 python -B trial.py rank|42，内存压力为 4 级，保留 143 条|
|nice -n 19 python -B recovery.py|0，断点和 15 次压力检查通过|
|nice -n 19 python -B resume.py 143|0，核对断点并在每次保存后多等一秒，收齐 256 条|
|nice -n 19 python -B trial.py grade|0，封存记录和逐题对照通过|
|nice -n 19 python -B trial.py check|0，核对 583 条来源，2 个篡改副本被拒绝|
|nice -n 19 python -B tests.py|0，隔离 SQLite，77 项通过、5 条 SWIG 弃用提示|

[回归用例](../../api/tests/test_weknora_stack.py)包括来源交换、遗漏记录、退化状态、重排上限、出处复用、权限与依赖不全拒绝。历史 WW 采集与新增路线的耗时边界不同，详见[报告](../../docs/weknora/PHASE7.md)。

## 从编纂材料出发验证 A、B、C、D

只读试验位于本机 `~/.local/share/stl/weknora-standard/phase8-20261224`。真实原文、问题、答案、锚点和逐条核验材料只留在这里。代码见 [compiled_evidence](../../api/catalog/services/retrieval/compiled_evidence.py)、[compilation_trial](compilation_trial.py)、[compilation_review](compilation_review.py) 和 [定向回归](../../api/tests/test_weknora_compilation_trial.py)。

### 先准备材料，再提出问题

1. 使用 stack_comparison.pinned 核对只读连接、活动索引、同一公开修订的整个来源清单和本机推理地址。固定现有导入回执、模型、词表及知识对象状态。compile_edition 在没有问题、目标位置或检索结果的条件下整理可回读的句子和跨节用词。可用角色提示和文内顺序辅助核页，没有自动采纳为学术命题的接口。
2. 登记设计、样本数量、评分口径和代码摘要。先从书名提出日常研究问题，登记另行核对的两组线索。之后再从以前未抽过的页抽样，给拟题者看两组有序词语。保留出题区间，允许同时命中完整覆盖该区间的其他窗口。封存所有问题和定位。不要把两组结果合并成一项成绩。
3. 对每题只编码一次，问题、分句和术语均不带答案。使用预先编制的原文摘录及并列用法片段做小批本机编码。向量只在进程内使用。保存每题推荐的原段标识和线索来源。绝不把原文检索限制在被选为摘录的页。
4. A 是原有每路最多 100 个候选的原文通道。B 是改版关键词回放和原版在线向量各 20，复用 STL 后续融合与重排。C 另检查公开权威词表及有完整原文的已发布编者命题。D 在 C 的基础上调用现有局部图谱和已发布 Wiki 的检索与依赖复核。正式层不接收草稿。C_shadow 和 D_shadow 分别增加机器摘录、跨节同词线索，成绩另列。每个候选提名只交原文标识。跨来源有先后和去重规则，绝不追加模型重排。
5. 六条路径均通过同一 stack_comparison.run_arm 回源。仅在隔离单进程内替换传输与辅助提名，线上没有这条实验链路。完全相同的两路输入、同一问题、相同程序、同序辅助提名只执行一次并标明复用来源。没有输入差异时只报告未触发，不声称两个方案同等好。
6. 只有日志完整、模型回执正常、修订和依赖仍有效才读定位答案。向量取回、融合后提名、重排前队列与最终队列分开检查。没有人工等级时保留未知，禁止将提示词共现作为观点正确率。
7. 核页时先用私人目录中的核页与跨节对读清单查 PDF 和相邻页。若要独立判读检索结果，只用问题匿名表及按修订和区间合并的核页表，暂不提供出题线索、具体路径和名次。重新访问时用已有账号的实际阅读权限调用 review_queue.resolve_for_review。关联合并只用于定位，同一位置的每个研究问题仍需单独判读。对机器草稿的认可必须走项目已有审核程序，本地清单不能授予发布资格。

当材料变化，先用 impact 计算受影响的条目，再逐一检查当前修订、区间和内容指纹。当前验证不执行写入、归档、清理、修改权限或生产切换。

### 本轮实际调用记录

在上述私有目录执行 `nice -n 19 python -B go.py 阶段名`，按顺序执行以下阶段。每次先经 TrialGuard 检查再核对业务连接只读状态。原始配置与授权只留在本机。这里记录已完成的命令，不要在本目录中重复创建或覆盖已有结果。

|阶段名|退出码|结果|
|---|---:|---|
|inventory、compile_book|各 0|核查公开修订和编纂状态，先固定 150 条摘录与 58 组线索|
|plan、draw、freeze|各 0|登记设计、问题先行封条和陌生页抽样，封存 30 道问题|
|collect|0|本机采集，90 次 Standard 原版在线调用，结束后确认服务停止|
|replay|0|60 条离线 Go 记录|
|rank、grade|各 0|180 条路径记录，实际重排 120 次，完整核验后计分|
|manage、desk|各 0|核页清单、依赖检查和本地编纂复核起点|
|empty|0|开封后比较 30 问的空库检查，不改主试验|

隔离 SQLite 执行 `nice -n 19 python -B tests.py` 退出 0，94 项通过，5 条 SWIG 弃用提示。编纂测试包含重叠与跨页定位、同词链接的关系边界、引用错位和撤回、跨范围禁止、公开记录检查及数据库错误。没有使用真实读者账号或向云端发送材料。
