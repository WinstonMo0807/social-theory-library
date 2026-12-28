# 第五十二步　二读时实际送入了哪些原文

2026-12-26。接续[句内核引](SELECTION_CUES.md)、[连续勘误](LINKED_CORRECTIONS.md)和[学术编纂规范](D2.md)。在原有四版二读的 58 次请求中，7 次有提示词超出当时送入的相邻句范围。这 7 次涉及 6 条不同原句。需要补读的理由是输入不完整。尚未判断其中哪些提示确实限制了论断，不能据此报告编纂错误率。

## 为什么需要单独核对

[连续阅读](../../api/catalog/services/retrieval/continuous_reading.py)的 context 保留完整句子作为位置依赖。传给 [二读程序](../../api/catalog/services/retrieval/ordered_compilation.py)的前文只含相邻前句的末 100 字，后文只含相邻后句的首 100 字。模型能选为证据的只有本次正文里的编号分句。今天能打开完整原句，仍不能说明当时输入包含了整句。也不能据此推断模型实际理解了哪些字。

[核对代码](../../api/catalog/services/research/reading_context.py)按当前授权和修订重新打开原回答，复算单句重试与正常请求，检查输入摘要、原文依赖、分句和引据。每次请求在相同连续区间最多向两边各查两句，保留中间原句，扣除已定位的标题。提示按原页字符定位，分别标明可选原文、仅作背景、部分送入和未送入。对同一原句按各项释义分开记录。已经选了一部分的句内缺口仍交给原来的核引处理。没有可用提案的记录也能单独回看。

[运行台](../../apps/stl-operations-macos/ordered_units_desk.py)的“章节论证 → 逐段编纂”在选择一版或两版后可输入 `#语境`，输入 `#语境 截短` 只看直接相邻句中用语未完整送入的情况。一次展示至多六组。点击原页时按原修订、物理页和字符核对。按完整原句计算的字符从 0 起算，右端不计。查询不会修改释义、关系、正式索引、私人笔记或署名。未改 STL 网页。运行台仅完成源码和本机后端验证，未打包、未替换安装版，尚未实际点击。

## 真实材料回读

|核查范围|观察|
|---|---|
|馆藏|全馆 58 版授权与修订清单。只有 4 版具备这批二读数据，58 次请求共 226 句、197 份待审释义。未新增任何初读或二读。|
|无可用释义|3 次共 7 句，4 项提案未通过绑定检查。首版在没有释义时跳过了一次相邻句截短，已改为保留三次原文待补读。|
|直接相邻句|带有提示的相邻句出现 32 次，去重 29 句。其中 11 次整句被截短，7 次提示用语也未完整送入，去重 6 句。按用语计，32 处仅作背景、10 处完全未送入，没有用语只送入一部分。输入外转述 5 处、条件 3 处、否定 1 处、异议 1 处。|
|再向外一句|34 次，去重 32 句、52 处提示。本来就不在本次请求内，单列作为延伸阅读。|
|可选原句|62 句有提示值得核对，89 处提示，178 个原句与释义组合未选用该句。其中 51 句被同一请求的另一份释义选用。不同判断理应可以选用不同依据，不能按次数判错。|
|原页与访问|完整模式 48 组，截短模式为其中 7 组。运行台后端 11 批，543 个页内片段核对版本、字符、原文和原页 URL。普通读者、超范围选择、伪造决定、未编版本及两类旧翻页请求共 6 项均拒绝。|

[只读验证程序](../../evals/weknora/contexts/reading_audit.py)共享词语规则，单独按物理页和字符集合计算提示是否在输入中。覆盖检查不能替代人工判断提示是否有学术意义。只读 PostgreSQL 重新核对当前两次勘误和权限。回执写入既有本机私有归档，只含计数和摘要，没有题面、原文或模型释义。最终回执 `5a236e568542e8568aadbdaa4fb65843bf59493fcde8b6e5a48d5d00967c1366` 已分进程重读。首版 `42b83b006b949567966ab4842c7f6dae2cd40ad5cab7210e7fe7804bbcd803d6` 留作比较，不合并计数。[新一轮学者题](SCHOLAR_TRIAL.md)封存摘要、[Wiki 工作稿](WORKSHEET_RESTART.md)离线回执再次核对通过。

## 验证与接续

使用项目原生 venv、只读环境、既有保护器和操作者检查。工作树根目录下，P 为既有解释器路径，PYTHONPATH 包含 evals/weknora、api 和本机隔离根。只读核对按顺序运行，退出码 0。

```sh
nice -n 15 "$P" -u evals/weknora/contexts/reading_audit.py
```

SQLite 内存测试由 TrialGuard 串行监测。在 api 目录下运行，退出码 0，共 143 项。初次测试修正了构造题的字符边界、未触发规则的例句和无待核项的预期。最终日志 SHA256 为 `d4d3b40cfc102ac457b9d7ee7b86256c601f47c980df932f20e08aabb2e124d2`。

```sh
"$P" -m pytest --tb=short --nomigrations -p no:cacheprovider -o addopts= -o tmp_path_retention_policy=all -c pytest.ini -q tests/test_reading_context.py tests/test_ordered_compilation.py tests/test_ordered_review.py tests/test_ordered_routes.py tests/test_ordered_wiki.py tests/test_continuous_reading.py tests/test_reading_progress.py tests/test_reading_dependencies.py tests/test_reading_routes.py
```

18:32 前后多次压力等级为 2。未启动隔离服务、加载模型、登录或试跑在线流程。未更动原请求窗口、正式检索和封存实验。待压力允许时，在独立批次比较这 6 条原句补入前后的发言者、限制、证据作用和反证处理，保留无可用释义和不适用的情形。另按未见材料对照成本和质量。只有通过人工复核才能确认解释改变和关系有效性。
