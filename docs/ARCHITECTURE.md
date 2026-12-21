## 2026 年 12 月 21 日　原书库已启用 Cloudflare 自动接管

同域名网关在原站健康时转交 Mac，故障时按 D1 状态决定唯一写入端。本机预生成匿名原页面，私有 R2 存储正文和受保护数据，记录服务逐次核验权限。原调度器负责收紧授权、回传、复核和交还。保留正式 Cookie 名，绑定仅转发指定访问凭据，换号或退出时清除另一端的会话。见[运行、验证与回退说明](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 21 日　原站在 Cloudflare 隔离验证

云端接管时可从私有目录读取原站不含身份数据的登录、读者中心、笔记本和馆藏列表页面，个人记录仍由内部记录服务按权限返回。同步遇到书目编辑版本冲突后保持云端写入，主游标停在冲突前，独立读取并核验读者记录。冲突解除后按原序核对已提交记录指纹，主游标追平后才能交还。见[本次验证与限制](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 20 日　原站离线读写与断电接管（本地候选）

原站登录表单支持显式准入的普通读者使用原密码证明，编辑保留通行密钥。个人记录用账号级加密对象及 D1 指针，依文献授权过滤。修改按顺序保存加密日志，读回同一记录的最新值，回传复核归属、权限、文档和本机版本。普通刷新时保留完整旧版，可能改变公开范围的变更仍需重新核对。权限与文件分离，维持原 R2 共用规则。见[实现、边界与验证记录](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 20 日　原站重启后的同步与切回（本地候选）

接管探测可额外读取 Mac 开机报告，普通就绪接口只查数据库和迁移。每日刷新不撤下内容和权限未变的可用版本。D1 有条件交还前先写本机待确认清单，响应丢失时依 D1 版本补记，保护清单未确认前继续生效。自动同步复用已有双进程 R2 队列。见[复核记录](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 20 日　原站自动同步、切回和 R2 共用（本地候选）

原域名使用同一入口，D1 的准备状态、在途写入数、版本号及已回传序号决定接管和交还。Django 先收紧失效授权，按原阅读权限生成文档和个人历史，原服务逐条接收变更。R2 中转独占 1 GB，离线最多 3 GB，热门保底 6 GB 并可借用余量。同一摘要的 PDF 只存一次，受保护时不得被热门轮换淘汰。见[规则与验证记录](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 18 日　归档 12 月 17 日公网运行版本

STL Intelligent 在原管理页按当前栏目和对象选择核对材料。受限内容保留在馆内。模型调用经过签名、预扣和额度限制。书目修订、阅读权限和发布仍由站内服务管理。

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
