# 分开检验主排名与编纂引据的用处

2026-12-28，第一百零四步。延续[产品与编纂规范](D2.md)、[新题同范围对照](PAIRED_TRIAL.md)、[旧题补读](COMPANION_READING.md)。仅本机隔离工作树。上步双向恢复树 d4101dcf2d4cbd5546fe80975ef659bbffaea61a，补丁 d2-selection-readings.patch 的 SHA-256 为 3b382855ba14d0abb934994621eb66c221652d57ed79fe5aae9c713d43de93b2。

## 能回答什么

主结果前二十能不能找到直接原话，与点开同一份编纂稿之后能不能补上定义、限定或反证，是两次不同的研究行为。两项分别评阅。补读中见到一段有用的原话，不能抵消主结果漏召，也不自动证明整段解释、发言者或思想承继成立。

[处理程序](../../evals/weknora/scholar/paired_review.py)沿用现有五路匿名评阅、版本权限和原页回切。每题合并 C 的主结果已经能展开的引据与另读提名、同稿关联引据。保留收到的完整选段，同一问题同一处只交给评阅者一次。机器角色、稿名、路径、原排名、预期书目与其他读者的批注都不传到评阅窗口。评阅人能看到问题、文献标题、原文、页码和前后文。同一原文在不同问题下分别评。没有材料的题保留，不能代填负例。

* 单独计算哪些原文字位超出 C 主列表和原有编纂反查。区分整处新增、局部新增、没有新增。若只有后半句新增，对全句的判断不能移作对后半句的判断。用同一题内页、版本、文件和字位的并集计数，重叠处只算一次。再与 D2 前二十比对。
* [独立评议程序](../../evals/weknora/scholar/reading_outcomes.py)重开正文和权限，逐段核回。只接受显式提供的已裁决人工包，沿用 votes_for 的本机目录、所有者、权限、摘要与评阅包校验。个人初评仍保存在原位置，程序不搜集个人记录。判断缺项、机器来源、非裁决、混入其他问题、时间异常或直接回答未核四项均拒绝。其他角色若四项未核齐单列待核。每题有材料才可判，分开报告 40 问与 8 个改写。记录评阅时间，不推算管理净工时。
* 现有运行台增加「第二轮 · 引文评阅」。无新应用、账号、凭据或权限。只读核对参考[运行台校验](../../evals/weknora/scholar/verify_desk.py)、[Mac 初评](../../apps/stl-operations-macos/blind_review.py)及[窗口源码](../../apps/stl-operations-macos/Sources/BlindReview.swift)。主结果、初选、全文补查与引文评阅采用不同摘要和进度。保留原网页与已安装程序。

## 第二轮真实材料回放

使用旧题、旧排名及第九十七步补读回执。重用 58 版、同一 808 份可用工作稿、原文和 C 主结果，不调用模型，不调整检索。沿用第二轮仅 676 份稿时的旧 D2 排名。因此以下可检验评阅流程，不宜用来比较同一套编纂材料的两种用法。

|检查|实际结果|
|---|---|
|48 个问题逐个对照旧结果和补读摘要|31 题有引文，17 题没有|
|按题计的引文|主结果已带出 27，补读 269，同一题两者共用 0，合计 296|
|跨题去重复查指定正文|215 处，221 个片段，5,739 个 Unicode 码点|
|逐题并集与旧回执|超出主结果及原反查 7,752 个字位，其中 6,429 个也在 D2 前二十以外。按题累加，和上行的跨题去重口径不同|
|实际运行台请求|有引文的每题查一处，另补全跨页。共 32 处，其中跨页 6 处。焦点 38 段，前后文 94 段，每次展开只开一次授权文献|
|错误与恢复|普通测试读者两个请求、布尔及越界序号、错题本和变动引文摘要共 6 次被拒。两次回到未评入口一致。未写个人评价|
|独立还原与回归|同一批 215 处再次核回，judgments False。241 项通过，5 个依赖弃用警告。Swift 仅语法检查通过|

第一次运行窗口校验器没有找到源码目录中的 operations_host。已将定位改为从当前工作树加载，并完整重跑。包内路径保留独立校验。未构建或替换安装包，未实际点击新版窗口。无读者评分、学术裁决、节省工时、资源净改善或生产验收结论。

## 回执和续做

以下为本机隔离目录的摘要。不要把题目、判断、原文或密码放进报告。

|项目|SHA-256|
|---|---|
|第二轮旧补读|85b80acd2fe82395bffffc04e4816130b33771ac0aa2dd343294e5efc0b7cc57|
|引文评阅包|7d8c689a78ba21c8783b9e339e2303adc2eb26b7f31bd00b125eb2a2aa3b5dcd|
|评阅包与来源分组回执|00fe6c90b453bba722c2458fbd0e105261c8eb67049e1b5c8cd3ca2af8278fa8|
|运行台|8e0e87b493a45fb124dca11950f9ce4fbc033da5c463953ab3c78df48744be66|
|重开核验，无人工判读|9f29d7108fd733b5f2f1e06a94d2e10e213f05a24d214e28a814945fe103041e|
|隔离回归 revisit-regression-fh1btjox|72a49dae62939e80f8b673f0ed4fba479cb072f8e6d8e9de968333fe8546a40f|

1. 同一隔离环境下，第二轮已完成 `python -m scholar.paired_review pilot`、`python -m scholar.verify_desk --current --reading`、`python -m scholar.reading_outcomes RECEIPT`。RECEIPT 取来源分组回执。无需重复生成。评阅包位于 scholar-trial-2/reading-旧补读摘要.json。
2. 第三轮按[第九十八步](PAIRED_TRIAL.md)先取两批各 24 问的检索结果，再执行 compare。compare 会核对 C 和 D2、补读，继而执行五路主结果及初选抽样的原文校验，最后才开书目预期。需要同时取得 comparison 和 exposure。缺任意一批、任一回执或结果顺序不符时停止。未改封存程序。
3. 新题两批均完成后，推进编纂前执行 `python -m scholar.paired_review prepare EXPOSURE COMPARISON`。得到真实包后才可登记第三轮运行台入口。主排名用 `python -m scholar.paired_review grade EXPOSURE COMPARISON`，补读用 `python -m scholar.reading_outcomes RECEIPT`。各自只有在得到相应独立裁决后才可附加 `--judgments 摘要`。补读包沿用 adjudicated-摘要.json，顶层 review 指向阅读包摘要，decisions 为有引文题目的完整数组。每题有 question、assessment、source 为 human、adjudicated 为 true、candidates。逐项给出 id、role、seconds、page_checked、quote_checked、attribution_checked、conditions_checked。不得从个人记录自动转入。
4. 00:39 复核封存程序、范围和两批 48 份提名及补读证明，均相符。两批仅有 queries.json。压力 1，交换 3,478.38 MiB，余量约 7,525 MiB。模型门槛为低于 3,470.38 MiB，连续八次余量至少 7,680 MiB，并检查服务、调度和有无同类任务。已在 context-session.deferred.jsonl 记录暂停。未启动模型，未开题。保留[待查图文计划](SCAN_REMAINING.md)和书库阅读检查点。
