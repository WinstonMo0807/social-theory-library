## 2026 年 12 月 23 日　书库运行台 1.5 · 本机交付

固定 Django 版本继续负责原生运维。原桥接通过短时子进程加载本机当前站点，私有管道传递版本化查询并复核身份。新增档案由业务服务和当前 ORM 负责，按来源查权与审计，独立开关默认关闭。策略只作离线预演。 见[核对与交付记录](stl4/OPERATIONS_15.md)。

## 2026 年 12 月 21 日　STL Intelligent 任务、问答和学术复核已上线

Django 校验身份、能力、来源、当前对象和版本。catalog.IntelligentStep 按操作者保存任务步骤与分支。确定性工具与 Workers AI 共用原业务权限。交互问答和深查共用每日 10,000 Neurons 的站内账本，预扣后按回执结算，自动和批量任务还有分层上限。模型不直接操作数据库。Pi 对照保留为试验代码，正式使用原签名接口。 见[发布与回退记录](stl4/STL_INTELLIGENT_RELEASE_20261221.md)。

## 2026 年 12 月 21 日　STL Intelligent 书评、章节与观点复核（仅本地）

书名查证新增按 ISBN 锁定原著目录、从期刊登记和出版社页面核对书评、按论文文末书目与正文引注定位其他研究。跨文献复核再按来源分组核对一次，回执串联，模型不接触本馆篇章。本馆章节按访问权限和当前修订实时定位。没有新增迁移。[实现与验收](stl4/STL_INTELLIGENT_REVIEWS_20261221.md)

## 2026 年 12 月 21 日　原书库已启用 Cloudflare 自动接管

同域名网关在原站健康时转交 Mac，故障时按 D1 状态决定唯一写入端。本机预生成匿名原页面，私有 R2 存储正文和受保护数据，记录服务逐次核验权限。原调度器负责收紧授权、回传、复核和交还。保留正式 Cookie 名，绑定仅转发指定访问凭据，换号或退出时清除另一端的会话。见[运行、验证与回退说明](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 21 日　STL Intelligent 跨文献复核（本地候选）

STL Intelligent 在初答与修订之间新增 deepen。问题来自初答，模型生成短语，服务端约束来源、校验开放许可与文献身份、搜索完整可读正文。按文献选句和编号，复核时仅发送已确认的公开摘录，回执绑定初答及来源。无新增迁移。[实现与验收](stl4/STL_INTELLIGENT_DEEP_READ_20261221.md)

## 2026 年 12 月 21 日　STL Intelligent 补查原文后自动复核（本地候选）

原有查证后增加可选 revise 阶段，只读受控来源的同段下文。服务端核对用户、版本、前序记录和开放许可。修订沿用原材料编号，复用 SourceRecord。交互与受控试验共用 10,000 Neurons 每日上限，保留后台任务的独立次数保护。没有新增迁移。[实现与验收](stl4/STL_INTELLIGENT_REVISION_20261221.md)

## 2026 年 12 月 21 日　原站在 Cloudflare 隔离验证

云端接管时可从私有目录读取原站不含身份数据的登录、读者中心、笔记本和馆藏列表页面，个人记录仍由内部记录服务按权限返回。同步遇到书目编辑版本冲突后保持云端写入，主游标停在冲突前，独立读取并核验读者记录。冲突解除后按原序核对已提交记录指纹，主游标追平后才能交还。见[本次验证与限制](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 20 日　原站离线读写与断电接管（本地候选）

原站登录表单支持显式准入的普通读者使用原密码证明，编辑保留通行密钥。个人记录用账号级加密对象及 D1 指针，依文献授权过滤。修改按顺序保存加密日志，读回同一记录的最新值，回传复核归属、权限、文档和本机版本。普通刷新时保留完整旧版，可能改变公开范围的变更仍需重新核对。权限与文件分离，维持原 R2 共用规则。见[实现、边界与验证记录](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 20 日　STL Intelligent 沿线索核对论文、书评和原文（本地候选）

沿用现有查证阶段。模型提出候选编号，程序限制可查询的 DOI、期刊路径与公开资料种类。按站点处理 Retry-After，合并核对并最多沿参考文献追查一层。可将模型的待查问题与已核实的开放论文同段匹配。本馆页码与片段在公开结果缓存之外按当前权限读取，无新增迁移。[实测和限制](stl4/STL_INTELLIGENT_FOLLOW_20261220.md)

## 2026 年 12 月 20 日　STL Intelligent 的开放检索与编纂建议（本地候选）

在既有管理接口按对象和回执分步查证。来源注册表记录用途和访问条件，SearXNG 可发现未注册网站。GLM 只提出短检索词和带材料编号的建议，资料筛选、权限和版本校验由后端负责。原文和页码在本机查询。本轮没有新增迁移。[功能与验证范围](stl4/STL_INTELLIGENT_ENTRY_20261220.md)

## 2026 年 12 月 20 日　原站重启后的同步与切回（本地候选）

接管探测可额外读取 Mac 开机报告，普通就绪接口只查数据库和迁移。每日刷新不撤下内容和权限未变的可用版本。D1 有条件交还前先写本机待确认清单，响应丢失时依 D1 版本补记，保护清单未确认前继续生效。自动同步复用已有双进程 R2 队列。见[复核记录](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 20 日　原站自动同步、切回和 R2 共用（本地候选）

原域名使用同一入口，D1 的准备状态、在途写入数、版本号及已回传序号决定接管和交还。Django 先收紧失效授权，按原阅读权限生成文档和个人历史，原服务逐条接收变更。R2 中转独占 1 GB，离线最多 3 GB，热门保底 6 GB 并可借用余量。同一摘要的 PDF 只存一次，受保护时不得被热门轮换淘汰。见[规则与验证记录](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 20 日　STL Intelligent 自动查论文与核对版本（本地候选）

学术问题先在 Django 校验对象和公开范围，每个题词查两库最多 112 条，最多保留 24 条并提供 12 篇摘要。Worker 单次论文对照预留 187.1872 Neurons，沿用每日 9,500 的停止线。新索引通过可选的只读接口返回有修订号和外发许可的公开资料。未连接新索引，未新增迁移。见[范围与实测](stl4/STL_INTELLIGENT_AUTO_RESEARCH_20261220.md)。

## 2026 年 12 月 20 日　STL Intelligent 的本次任务与论文核对（本地候选）

Django 按权限读取 Crossref 和 OpenAlex，绑定原题、目标、对象和版本。Worker 新增签名 study 请求，最多 2,048 输出 tokens。问答和验证共用 9,500 Neurons 的日停止线，后台批次仍受原有限制。没有新增迁移，线上协议未改。见[流程、用量和验证范围](stl4/STL_INTELLIGENT_SCHOLARSHIP_20261220.md)。

## 2026 年 12 月 19 日　STL Intelligent 完整回答与选段填入（本地候选）

Django 问答通过签名 answer 合约获取可见正文，材料和程序提醒独立返回。每次预留 80.384 Neurons，共用 9,500 的交互停止线。30 分钟缓存按管理员、登录版本和材料指纹区分。review_answer 仅复核，不调用模型。原编辑器负责保存。本轮未增加迁移，未部署。见[完整回答与验证范围](stl4/STL_INTELLIGENT_FULL_ANSWER_20261219.md)。

## 2026 年 12 月 19 日　STL Intelligent 跨页问答与学术核对（本地候选）

沿用 answer 动作，按身份重查当前对象和比较双方。隔离任务记忆与标签页线索。问答预扣和原有任务共用一份账本，问答停止线为 9,500 Neurons，不能统计其他项目。未修改生产配置。见[用法与验证范围](stl4/STL_INTELLIGENT_DIALOG_20261219.md)。

## 2026 年 12 月 19 日　STL Intelligent 随页问答与 GLM 诊断（本地候选）

只读动作 answer 复用管理端权限和现有推理入口。由页面绑定对象和字段，追问只保留对象引用。模型与联网分开确认，发送前后复核来源，未保存表单不进入问答模型请求。没有新增迁移。见[用法与验证范围](stl4/STL_INTELLIGENT_ANSWERS_20261219.md)。

## 2026 年 12 月 18 日　STL Intelligent 馆藏查缺、出处核对与 GLM 对照（本地候选）

私有任务加入馆藏查缺、按版本加选、出处判断和选读排序。重新读取来源并核对方向、修订、页码和权限。草稿选引语通过只读后台预览，只返回已发布且仍可阅读的原文。没有新增迁移。Pi 适配和原生工具调用只在试验目录，正常 Worker 保持原入口。见[实测与适用范围](stl4/STL_INTELLIGENT_AUDIT_20261218.md)。

## 2026 年 12 月 18 日　STL Intelligent 批量核对与续作（本地候选）

复用私有队列及候选迁移 0107。每个批次绑定管理员、版本和文件，完成后按批次号和摘要建立唯一任务节点。断开后可补回任务链接。现有任务接口增加分支续作、历史筛选和按需核对馆内来源。Pi 试验依赖与正式服务分开。见[操作与验证记录](stl4/STL_INTELLIGENT_WORKFLOW_20261218.md)。

## 2026 年 12 月 17 日　STL Intelligent 页面上下文与整理任务（本地候选，未上线）

原浮窗按栏目提取当前字段，区分可授权的阅读问题和馆内草稿。任务独立于模型存放，以权限、版本、证据和确认摘要约束操作。新增迁移 0107 及私有任务接口。Pi 仅在独立试验入口使用。正式 Worker 仍为签名 JSON 服务。 正式版本保持 `09dfedde`，新表仅在隔离库迁移。见[实现、验证边界与切换说明](stl4/STL_INTELLIGENT_CONTEXT_20261217.md)。

## 2026 年 12 月 18 日　归档 12 月 17 日公网运行版本

STL Intelligent 在原管理页按当前栏目和对象选择核对材料。受限内容保留在馆内。模型调用经过签名、预扣和额度限制。书目修订、阅读权限和发布仍由站内服务管理。

## 2026 年 12 月 17 日　STL Intelligent 成稿查证与指定书目对读已上线

运行版沿用 Django 和原编辑器。正文查证仅传局部题名和短引给馆内接口，确认时重查修订。阅读路径由题名查公开版本，按原流程勾选材料。Pi 只在隔离环境实测，没有作为线上依赖。不同页面使用各自的字段清单及已保存对象。未将全部草稿或历史输入发送给模型。

## 2026 年 12 月 17 日　STL Intelligent 成稿查证和指定书目对读（本地试验，未上线）

编辑器按正文段落提取候选，原审核接口新增仅馆内的 `citations` 动作。每组最多 8 项，使用激活书名、现行原文修订、可读片段和原页字符位置。确认时重放请求、复核身份和版本，再由原编辑器写入段落引用并沿用草稿保存。阅读路径按两个明确题名找公开版本，缺失或多版时停止，继续使用原资料勾选和额度检查。外置 Pi 试验仅可消费宿主预选材料，不能保存或发布。生产依赖和云端调用不变。

## 2026 年 12 月 17 日　STL Intelligent 原版浮窗已上线

正式站原编辑器内的助手按栏目取材。公开检索与模型分开。Mac 负责权限、版本、可发送材料、签名、配额和结果核对。独立 Worker 只调用 GLM-4.7-Flash。对读由模型选择候选和角度，再由本机用原题名拟问。题名提示只评估阅读目标或问题，忽略通用的对读指令。未通过校验的模型回答不填表。批次仍由同机普通 Celery 处理，每分钟最多一份。后台、数据库、R2 分发、NAS 和索引架构不变。

## 2026 年 12 月 17 日　STL Intelligent 原版界面与上线前复核

原浮窗保留。参考资料查询与 AI 分开，学者字段对象和表单回调仅留前端。学者按同名、年代、已有值和锁判断能否填空。手建书目复用编号签名候选。对读和短稿有各自的目的字段。普通检索与关联作品发送前按当前公开快照匹配，候选来源和修订参与分栏校验。书目和权限沿用原服务。

## 2026 年 12 月 17 日　STL Intelligent 逐页实走和五套离线界面

管理端原浮窗新增 references 只读查询。短词经类型、来源开关和隐私检查后请求开放目录，结果与模型选材分离。对读快捷入口按当前激活版本取题名，模型选择两个编号和角度，本机校验后拟问。学者按人物主键去重。主题预览只接受与当前选择一致的说明。不改数据模型、编纂或发布流程。 [查看验收范围](stl4/STL_INTELLIGENT_GUIDE_20261217.md)

## 2026 年 12 月 17 日　STL Intelligent 外发修复与策展复测

管理端沿用单个浮窗。intelligent_sources 核准匿名阅读副本与当前正式修订，intelligent_harness 先判定馆内限制。intelligent_operations 只查询操作者自己的收件。intelligent_context 读取既有工作台、预检、正式快照与发布事件。intelligent_evidence 复核原词、方向、说话者及对读问题，传输排序与显示行号分开。临时选段只存版本标识与摘要，每次重查范围和授权。沿用共享 UTC 额度账本，无新表或新服务。[复测与限制](stl4/STL_INTELLIGENT_GUIDE_20261217.md)

## 2026 年 12 月 17 日　STL Intelligent 分栏核对与选材

现有管理端通过 guide 请求确认当前对象、修订和可发送行，再以固定模板执行一次 GLM 核对。服务端重查身份、来源和引用。特别策划选材只发确认过的公开题名和可选短问题，保留原任务回执与草稿采用语义。复用现有单机额度记录，无迁移。[逐项范围、测试与未完成项](stl4/STL_INTELLIGENT_GUIDE_20261217.md)

## 2026 年 12 月 17 日　STL Intelligent 开发候选

管理台浮窗复用现有编目、字段锁、策展项目权限、已发布关系和原文检索。Django 调度查询，独立 Worker 固定使用 GLM-4.7-Flash，实时与批次共用本机额度记录。单次 ISBN 或 DOI 查证直接调用开放书目源。唯一版本匹配且核心字段无冲突时，沿用与管理员绑定的签名预填。保存由原编目接口处理，保留来源和待核状态。[功能、额度与验证记录](stl4/STL_INTELLIGENT_20261217.md)

## 2026-11-15 已有公网 MCP 与源码统一

tools/stl_mcp 已补回既有 Streamable HTTP 安全/上传接入，与当前 stl-mcp 的四个运行模块匹配。复用网站身份、权限、入库和机器待审草稿，没有新增正式数据库或发布权限；下文 11-12 的“只有本机 stdio”是更早状态。当前计算服务已迁至 Mac，文件仍在 NAS；deploy/mcp 的 NAS 脚本保留为历史材料，本轮没有执行或发布。来源核对见 stl4/SOURCE_RECONCILIATION_20261115.md。

RAG/持续 Wiki 的完整知识底层改造继续保留在 codex/stl-knowledge-intelligence（b3019d16），不随此次公网代码整理合并。

## 2026-11-14 隧道出口与静态交付优化

业务继续为同一Django、Vinext、数据库、队列、搜索和NAS存储。仅cloudflared出站到Cloudflare的两个官方IPv4目标网段经既有mihomo香港出口，内部桥隔离，无新公开监听。主QUIC连接、停止态HTTP2备用和小型systemd守护沿同一隧道/源站工作，没有第二套书库或新身份系统。CSS采用既有admin路由样式，字体定义独立内容哈希文件，欢迎演示React.lazy按视口加载；接口和内容契约不变。见stl4/EDGE_CSS_PERFORMANCE_20261114.md。

## 2026-11-14 书库浏览与私人工作台

新增/library为现有公开WorkList API的独立前端视图，作品级created_at/title排序、服务端分页；搜索与探索继续使用原服务。/account全部次级路由统一ReaderWorkspace外框，导航/查找/新建只调度已有路由，子模块仍负责本人鉴权、数据、写入与任务。不建立第二套馆藏、私人资料库或身份体系。首页只调整最近入库至荐书区域，根入口/与/home职责保持。

## 2026-11-14 检索页内连续研究与原版页面

S4检索复用既有发现/书目检索接口；SearchResearchDock在同页复用私人研究接口。每轮context_refs与scope独立快照，选段仍由服务端核对原文偏移；不新增私人资料库。SourceExcerpt清洗仅影响显示，引用继续使用原始来源。DiscoverySourcePage在读者展开时先校验来源及版本，再沿既有distribution access/PdfCanvas显示单页PDF，关闭自动预取；不新增检索任务、OCR或模型调用。结构提示是本地展示规则，不能视为结构识别的准确性保证，所有段落均保留原页入口。

## 2026-11-12 本机 Codex MCP 策展

tools/stl_mcp 是本机stdio接口，通过现有严格主机校验的SSH通道在原API容器内启动固定Django命令分派，复用原编目、编辑修订、规范实体、EvidenceCuration与AuditEvent。没有远程MCP监听、第二套馆藏或数据库schema变更。模型仅可调用白名单读取/草稿命令；固定账户、token_version、作品范围、对象关联、人工锁、版本与逐项回执在服务端重核。独立本机SQLite仅存不可变计划、原请求编号及耗时，不承担正式业务状态；机器待审与人工确认/正式发布分开。三书6项维护增补已真实保存并跨进程回放验证。边界与实测见 `stl4/LOCAL_MCP_CURATION_20261112.md`。

# STL 当前架构

当前架构文档已集中在 [docs/architecture](architecture/README.md)。基准为 2026-11-09 公网 STL 4.0 `curation-publish-r1`，包含实际运行文件核对、源码调用关系和只读页面观察。

| 主题 | 当前入口 |
| --- | --- |
| 产品与系统 | [项目概览](architecture/00_PROJECT_OVERVIEW.md) · [C4系统](architecture/01_SYSTEM_ARCHITECTURE.md) · [运行容器](architecture/02_RUNTIME_ARCHITECTURE.md) |
| 前端与管理端 | [前端架构](architecture/03_FRONTEND_ARCHITECTURE.md) · [管理地图](architecture/04_ADMIN_INFORMATION_ARCHITECTURE.md) · [组件](architecture/05_ADMIN_COMPONENT_MAP.md) |
| 数据与策展 | [领域模型](architecture/06_DOMAIN_MODEL.md) · [知识关系](architecture/07_KNOWLEDGE_GRAPH_AND_RELATIONS.md) · [流程](architecture/08_CURATION_WORKFLOW.md) |
| 服务与安全 | [API](architecture/09_API_AND_SERVICE_MAP.md) · [异步/OCR](architecture/10_ASYNC_TASKS_AND_OCR.md) · [权限](architecture/11_PERMISSIONS_AND_SECURITY.md) |
| 维护 | [设计系统](architecture/12_DESIGN_SYSTEM_AND_PAGE_PATTERNS.md) · [部署](architecture/13_DEPLOYMENT_AND_OPERATIONS.md) · [质量](architecture/14_TESTING_AND_QUALITY.md) · [问题](architecture/15_KNOWN_ISSUES_AND_OPEN_QUESTIONS.md) |

完整管理端入口、组件/接口清单、模型消费者及生命周期在架构目录中交叉链接。机器生成的引用只证明源码关系，实际语义和权限仍由对应章节说明。

旧增量文档保留在 [Git 历史快照](https://github.com/WinstonMo0807/social-theory-library/blob/315a3c48442afc9cafc79718c152e5e70352b13f/docs/ARCHITECTURE.md)。它是历史记录，不作为4.0当前架构入口。未来架构变更直接维护新目录，并更新[版本与证据](architecture/AUDIT_BASELINE.md)。
