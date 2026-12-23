# 书库运行台 1.5 · 2026-12-22

## 开工审查与边界

从 main 23129e4e 独立工作树起步。主树已有 CURRENT_PROGRESS、docs 五份跟踪文档和未跟踪的 NAS、图像及 Cloudflare 文档，留在原处。另有 perf 工作树和旧原生实验，均不合并。未找到 1.5 分支。已安装 1.4（5）严格签名验证通过。Mac arm64、macOS 27.2.1，CLT Swift 6.4.2，以 Swift 5 模式面向 macOS 14。构建 Python 3.9.6，业务 venv 3.12.16、Django 5.2.19。根目录历史手册 NEXT_DEVELOPMENT_MANUAL.md 在该版本缺失，以 stl4 和实码为准。下列行号指基线。

| 来源和消费者 | 核对结果 |
|---|---|
| apps/stl-operations-macos/build.py:36–70，LocalClient.swift:10–64，bridge.py:50–144 | git archive 固定 2338088b 加应用 api 覆盖。原私有管道经 LoginView、RefreshToken 与 VersionedJWTAuthentication 校验用户和版本，再判 VIEW_SYSTEM_STATUS。保留事务、登录和错误码。 |
| Sources/App.swift:38–77，Workspace.swift:184–228，Store.swift:124–210 | 原 30 秒循环和小时范围任务首次重复采样。⌘1–9 保留，⌘R 刷新，字体、字号、深浅色、通知、登录退出保留。新增栏目不能用 Character("10")。 |
| api/catalog/services/operations_desk.py:25,299（应用覆盖），KnowledgeDesk.swift，DeskForm.swift | 知识总览、索引逐书/片段/交付/抽查和索引切换、编纂订阅/阶段/逐书/跨页/试验库、成果证据及审核沿原路由和版本检查。分页、详情和抽查暂停/继续保持。 |
| 同目录 operations_runs.py:73,117,192,264，固定版 operations.py:141,241，operations_host.py:189,307 | 运行概览、任务状态与历史、后台服务及执行器、Mac 资源 1/6/24 小时、告警已读按账号。暂停/恢复/取消/重试保留版本、请求号和确认。复用 CPU、GPU、压力、交换、磁盘采样与服务延时心跳。 |
| web/components/admin/workflow/intelligent-client.ts:3，intelligent-intake.tsx → api/catalog/urls.py:282–284 | JWT、X-Editor-Owner 与 editor 权限检查。ReviewView:179 分派 entry、answer、review、引用、材料、队列，IntelligentView:244 按版和当前原文提取，TaskView:411 保持 owner 范围，:460 起写入不可变步骤。models.py:6681 与 0107 仅能证明状态、请求、父步骤，无历次完整问答。 |
| api/catalog/intelligent_queue.py:86,138,191，services/intelligent_review.py:133,245，intelligent_long_answer.py:272，intelligent_discovery.py:85 | Celery 每拍最多一版，resume_local 仅关闭联网和云调用。材料、学术查找、筛选、文献复核及改稿经业务层返回，非流式。决策与缓存可使一次操作产生零至多次尝试。 |
| api/catalog/intelligent.py:153,159,189 → deploy/cloudflare/intelligent.mjs:2,288,325,338 | HMAC、固定 Worker URL、GLM 4.7 Flash 合约，429 停止，超时保留预扣。模型别名配置 common/ai_runtime.py:219,352 不能证明接通。analytics.py:64,80 的匿名统计不参与。 |
| api/distribution/edge_budget.py:28–99，intelligent_budget.py:34,72,90,110 | 共享 UTC 日，32 天滚动，文件锁加原子替换。status 的 calls 未扣各 lane ceiling，监控还要按 reserve_model 的限制取最小值。实测 6 个日期，有一日总次数大于可归属次数，差数不得补给个人。 |
| deploy/macos/public_mcp.py:7–29，api/config/settings.py:1042，distribution/continuity.py:204 | launchd 公网站点进程由 serve.py 加载 webenv，实际额度路径来自其 API 旁的 .stl-edge 符号链接。旧包 settings 和 webenv 都没有这个值。已比对部署中预算、配置、任务、权限与签名源码同基线。连续性仅取既有本地健康回执，不触发同步、回源或切换。 |

### 兼容方案

旧桥接进程不能加载第二套 Django 注册表。只在查看新页时按需启动短时子进程，复用系统 launchd 明确指定的工作目录及当前 Django，继承已有服务环境。只通过父子匿名管道传短期 access JWT 和限长白名单查询，重新校验用户、角色、版本。客户端不能指定模块、路径或身份。无监听、无自动迁移、无模型调用。站点版本不支持时降级。未来敏感正文由当前服务授权和审计，旧 ORM 不碰新表。无生产采集、模型切换、UI 定稿或网站发布。本轮用户直接授权本机应用替换。

### P0 测量

固定基线提取 api 并覆盖应用 api 后，在独立 PostgreSQL 18.7 Unix socket 上执行 python -m pytest tests/test_native_*.py，52 通过。首次隔离配置错误指向 localhost 被拒，改用 URL 编码 socket 后重跑。旧应用资源目录加载固定测试管理员，数据库强制只读，预热一次再测 20 次，summary 含前五任务中位 29.05 ms、p95 41.60 ms，当前任务 18.99 / 25.17 ms。home、compile、outputs 读入口可返回。未在正式库操作任务或审核。

## P1 监控

私有 op=intelligent 的 query 使用 version=1、kind=snapshot、days=1/7/30、page 从 1 开始、threshold 为 50 至 100。当前服务按原身份规则验证，每页 20 个账号。generated、modified、reset、at 使用 Unix 秒，天按 UTC 切分。quota 缺失即未知，history 的空日不插值。used、limit、remaining、pending_max 以 Neurons 表示。calls 是预留次数，pending 未结算，estimated_calls 是旧计量缺口。remaining 是账面差额，lanes.calls 才是单条通道在当前账号下的预留上界。告警与恢复复用本机通知，变化仅保留本次登录最近 20 条。未接外部账单。

1.5（6）首轮构建并严格签名通过。固定测试管理员只读 30 次，监控聚合中位 3.28 ms、p95 6.37 ms（不含进程冷启动），9 条通道与已部署预算计算核对一致，读取前后文件哈希一致。发现历史非数字标识，按未归属展示。隔离库 python -m pytest --reuse-db tests/test_intelligent_monitor.py tests/test_intelligent_review.py tests/test_intelligent_dialog.py 72 项通过。node --test deploy/cloudflare/worker-tests.mjs 16 项通过。未调用模型。

## 0108 结构检查点

仅增加 catalog 的 IntelligentInteraction 和 IntelligentAttempt，沿用账号、步骤 ID 和既有 ingestion.AuditEvent。对既有步骤没有写入或级联修改。归档表独立于公开模型与同步投影。无表时保持旧版可读。迁移不含回填，生产尚未执行。

## P2 · 授权交互档案与来源

0109 在交互上增加 bindings。隔离 PostgreSQL 从 0109 回到 0107 再迁到 0109 成功，makemigrations --check --dry-run 没有漂移。反向迁移会删掉新增数据，只在空白演练库使用。实际回退应先停采、保留表和受保护的备份、恢复服务代码。启用前还需演练已采集数据的加密备份、权限隔离和抽样恢复。

### 从入口到记录

| 入口 | 记录位置与语义 | 已做的隔离验证 |
|---|---|---|
| ReviewView → intelligent_answers.answer 及 long_answer、discovery | 表单核验后接收问题、明确提交的选段和上下文，保存返回给客户端的可见对象。后续通过不可逆的 prior 摘要关联 | 双对象问答、来源、后续、一次云端模拟、超时和撤权 |
| ReviewView → intelligent_entry.entry、intelligent_review.review | 编目各阶段以 entry.stage 分类。复核、检索、证据和材料按 action 分类，保留业务版本、采信依据和可见修改 | 编目、复核、凭据剔除、中文检索、阈值拒收 |
| IntelligentView.post | 版本、原文件 SHA、正文修订和权限级别，关联预览或提取结果 | 版本预览、原文件换版、撤销读取 |
| TaskView.post → perform | 任务保持原 owner + request_id 幂等，保存步骤、父步骤、提交内容及可见结果。恢复已有页面、历史翻页不重复采集 | 新建、重试、分叉、补关联、超期 |
| intelligent_queue.manage、advance | 开始、暂停、续作、取消按交互记。每份实际复核用批次、位置和 generation 组成唯一编号。resume_local 只沿用本地材料流程 | 取消、队列逐版执行、撤权 |
| editorial_assistance 的 request、run、assistance_action | 含 cloud_titles 的策展任务按 job 分组，申请、执行、采纳、忽略和重试分别记录 | 已测申请、模拟云端生成与读取。其他动作尚需逐个核验 |
| signed_turn → reserve_model → settle | 一个交互可有零次或多次尝试。仅在预留成功后计一次，记录 lane、发送的材料行、耗时与收到的用量。合约模型取 Worker 的固定值，不能据此证明服务商内部调度 | 模拟用量、超时保留、原 HMAC、限流与预算测试 |
| Web 编辑器 → draft_event | 编辑器用 X-STL-Archive-Version: 1 请求 archive_ref 后，明确填入、撤销时才提交变更。旧客户端响应不增加编号。客户端回执不证明已写站或发布 | 插入、重放、冲突、撤销、跨账户拒绝。未覆盖所有浏览器编辑操作 |

采集入口见 catalog/services/intelligent_capture.py。版本 1 的 CATEGORIES 保留原操作名，未知分类归入“其他”。不采集配额、列表、队列状态和历史翻页，不拼接匿名统计。现有接口一次返回最终对象，未实现流式拼接。模型推理过程、内部模板、认证字段和已识别的凭据不进正文，不能保证识别用户任意粘贴的秘密。未保存的历史不回填。

### 私有查询与数据字典

- 同一 op=intelligent。kind=list 允许 days、account、category、operation、model、status、conversation、q、cursor。按 UTC 近 1、7、30 个自然日，时间和 UUID 倒序。中文 q 是 JSON 子串匹配，未建大规模全文索引。签名游标绑定查看人、筛选条件，30 分钟有效。每页最多 20 条，最多扫描 100 条候选，连续不可见的长区间可能使较早记录无法通过这一页找到。普通对象按类型批量查权，正文延迟加载，复杂来源仍须逐条复核。
- kind=detail 或 export 仅接受一个 id，返回 version、id 及 JSON 字符串 body。输入及输出各限 1,200,000 字节，详情限 2,700,000 字节。单条导出重新鉴权，客户端用独占创建和 0600 权限写新文件。每账户每分钟每类查询最多 60 次，导出 5 次。400 参数或版本错，401 会话失效，403 权限不足，404 不存在或无权，429 频率限制，503 依赖不可用。
- id 是交互，request 是业务请求号或服务端分配的标识，conversation 是会话或原批次，step 指向原步骤。submitted、visible、bindings、attempts 分别为经筛除敏感字段的提交内容、可见结果、来源标识和实际尝试。模型尝试状态 received 仅表示收到返回。reserved_units、settled_units 每单位 0.0001 Neurons，计量、保守结算和未结算分开。prompt_tokens、completion_tokens、neurons 的 null 表示未知。汇总仅对非空值求和。
- 交互 status 分 completed、partial、pending、unknown、failed、cancelled。聚合显示尚可见记录的起点、交互和尝试数、成功与失败数及平均耗时。按账号、来源、请求号唯一，匿名流量不入库。无原生业务请求号的独立提交分别记录，不按文字相似性合并。
- 需原监控、证据、编辑和运行能力。跨账户再要求馆主身份及审计权限。按当前账户状态、来源和版本复核，续答和草稿还要查上游。来源索引未写完时拒绝正文。审计使用既有 AuditEvent，不记录正文和查询词。档案不进入站点公开数据和连续服务投影。
- 开关 STL_ARCHIVE_ENABLED 默认关闭。STL_ARCHIVE_NOTICE 为确认的告知版本，STL_ARCHIVE_DAYS 为 1 到 3650 天，STL_ARCHIVE_MAX_BYTES 为两张表含索引的接收阈值。缺项停采。阈值不是并发硬配额。过期或手动隐藏后不可查看，期限内可按审计记录恢复隐藏项。无自动物理删除。清理范围、留存、备份、告知和权利申请流程待馆主确认。
- 容量示例只用于规划。假设每次含尝试平均 32 KiB，每天 200 次，保留 90 天，正文约 563 MiB。若索引和版本增加一半、留两份完整备份，合计约 2.47 GiB，另计 WAL 与临时空间。实际按 PostgreSQL 表大小和备份抽样重算。
- 写入异常报脱敏错误，设置 24 小时缺口信号，原请求不重跑。reconcile 先由馆主恢复可校验的最终结果，再核对最多 100 条超过 10 分钟的待写记录。仅能关联原任务时只补步骤，结果标为未知。
- 可选 STL_ARCHIVE_OUTBOX 默认为空。仅在初始交互已有记录、可见结果和来源索引已生成、最终保存遇到数据库错误时暂存。使用已有 reading.services 私密数据加密和独立密钥。目录须专用、本机私有、绝对路径、归运行者所有且权限为 0700，拒绝符号链接及源码、媒体、静态和边缘同步目录。文件 0600，最多 32 份，每份密文最多 4,000,000 字节。恢复核对身份、请求编号、告知版本、期限和当前记录，事务提交后才移除已处理的临时文件，异常文件留待受权核对。不自动调度。已用合成数据验证数据库故障、错误密文、权限、容量上限、关闭、重放和审计。
- 写入前崩溃、数据库和暂存同时不可用、超限、授权撤回或密钥丢失时可能无法恢复。过期或异常密文的处置、所有工具与采纳链路的归档核对、撤权全矩阵、并发容量及查询计划验证仍待完成，尚不具备生产全量采集验收依据。

## P3 · 仅用于隔离预演的调度协议

catalog/services/intelligent_policy.py 没有注册到线上进程、URL、管理命令或应用按钮。ProviderAdapter 约定 capabilities 返回已核验的能力和健康，invoke 和 normalize_result 留给以后验证的适配器。当前没有本地地址、推理实现或可写的调度设置。账户、端点别名及能力必须由可信服务解析。

| 输入 | 判定 |
|---|---|
| Turn 与 Snapshot | 包含服务端身份、请求号、通道、版本、输入和输出上限、所需能力及执行状态。同一版本的只读观察才可用。非全新任务拒绝重放 |
| auto | 只接受已批准、已核验、明确免费且支持本任务的云端候选。对应通道受限或明确停机才评估本地。未知账本和不明云端状态停止 |
| cloud 与 local | 只考虑指定一方。未核验、付费或超出上下文及输出能力时停止。没有自动跨端重试 |
| Capacity | 内存压力、可用容量、CPU/GPU 余量、书库任务负载、并发空位和失败退避都须可接受。默认全部不放行，不臆定硬件阈值 |
| Preview、Proposal | 只返回候选、理由或拒绝。变更提议要求馆主、明确确认、版本和一致的请求回执。无落库、无生效版本、无端点调用 |

现有 ask、long_answer、discovery 等最终走 signed_turn。旧约束保持不变，包含签名、Worker 白名单、禁重定向、预留、超时、限流、验证与结算。study 的请求体上限 15,400 字节，其他 2,400 字节。连接超时 4 秒，读取按 study、answer、其余分别为 55、42、20 秒。预演中的可用次数不能替代实际调用前的带锁预留。tests/test_intelligent_policy.py 的 30 项隔离测试通过，覆盖模式、通道阻断、未知状态、超时、部分结果、重复、资源和策略验证。尚需确认本机接口并核验结构化输出、证据、计量和负载，再做正式并发准入、幂等回执、切换及社科同题评测。

## P4 · 本机替换与实测（12 月 22 至 23 日）

本轮直接指令授权本机安装。已从 1.4（5）升级到 1.5（6），安装在“应用程序”原位置。保留原身份、登录入口、已有用户设置与业务数据。旧包用 ditto 保留顶层目录归档，SHA-256 清单通过，解包对照旧版 930 个文件无差异且严格签名通过。使用同卷原子交换。现有应用与预检包完整目录比对相同，签名为本机临时签名。12 月 23 日重新启动，核对可执行文件来自安装位置。未改主工作树，未推送，未发布网站、Worker 或服务器，未迁移正式库。

### 可复查的操作

| 范围 | 证据和边界 |
|---|---|
| 安装版窗口 | 在知识总览、菜单和边栏确认原九项及两个新入口。点开 Intelligent、账户活动，未登录时要求登录。Mac 资源可见。未逐项人工重做登录后的快捷键、知识审核与任务写操作 |
| 身份与读数 | 本机站点固定测试管理员通过，普通读者、错版会话、伪造身份被拒。12 月 22 日凌晨观测到上一 UTC 日占用 1459.1295 / 10000 Neurons、69 次预留、0 个未结算。12 月 23 日复核当日为 0，九条通道与站点计算一致，前后账本哈希相同。以上仅是采样时的本机记录。主机连续两次采样得到网络收发、CPU 与内存压力 |
| 旧业务兼容 | 固定后端加应用覆盖的隔离 PostgreSQL 环境，基线与候选分别 52 项通过。原桥接在合成账号下读取 summary、events、runs、home、index、compile、outputs 成功。非法 JSON、越界参数、错版、冒用身份、读者与退出后访问均被拒 |
| 登录后原生视图 | Swift 解码与权限失效清理通过。额外用临时清单指向隔离站点源码、私有测试库及空账本，经 LocalClient 和原生 Store 登录。NSHostingView 离屏加载九项原页面及两个新页面，验证合成档案列表、中文查询、详情、导出响应和退出后 401。未将真实正文导出，真实窗口登录后的完整手工流程仍待核实 |
| 档案开关 | 首次整套开启档案时 4 项回放检查发现新增回执改变了旧的响应。加入版本协商后全部恢复。当前使用的正式站点未开启正文档案。云端账单、提交模型、真实自动切换均未测试 |

### 同机性能

时间均为毫秒。下表依次列出中位数和 p95。两次对照负载均有波动。

| 测法 | 1.4 | 1.5 |
|---|---:|---:|
| 首轮概览含前五任务，每版 20 次 | 29.05 / 41.60 | 28.95 / 45.10 |
| 首轮当前任务，每版 20 次 | 18.99 / 25.17 | 24.19 / 27.02 |
| 再测概览，两版交替，预热两轮后每版 60 次 | 34.87 / 64.52 | 37.72 / 55.33 |
| 再测当前任务，同上 | 25.47 / 49.41 | 26.05 / 48.02 |
| 实际站点监控子进程，带身份校验的 30 次热读，12 月 23 日 | 无 | 1.60 / 2.30 |
| 隔离登录管道，30 秒间隔，62 次，统计去掉首次 | 无 | 50.23 / 834.88 |
| 安装版隔离复查，同间隔 11 次，统计去掉首次 | 无 | 58.35 / 630.24 |

- 30 分 44 秒的隔离长测有 62 次请求和 62 次响应，8 次超过 500 毫秒，最慢 1561.40 毫秒。慢读集中在第 9 到 19 次。最后 20 次的桥接与监控进程 RSS 分别在 27152–28816 KiB、29232–30528 KiB 之间，未持续上升。复测最后一次 630.24 毫秒时主机内存压力为 critical，仅能说明同时发生。长测未达到 p95 低于 500 毫秒的目标。
- 未登录的窗口空闲抽样，旧版 70 秒、候选约 19 分钟，末次 CPU 均为 0.0%。抽样时间不等，不能证明持续开销差。首轮两个查询的 p95 增幅超过 5%，交替复测未复现。尚不能确认性能稳定达标。索引繁忙时的检索延迟、应用独占磁盘和网络 IO、长时间前后台实际轮询和长期驻留仍待核实。
- 现有刷新循环为 30 秒。前台可见时更新，开启通知时后台每四轮更新一次。监控合并在途请求并按失败次数退避，丢弃失效会话或旧查询结果。主机按原采样间隔取数。未加长期监控服务。

### 回退与下阶段

退出应用，先保留 1.5 副本。旧版归档位于当前用户 Library/Application Support/STL/operations/backups 中日期以 20261222-1.4-5 开头的目录。先核对 SHA256SUMS，在临时目录解压，确认版本及签名后再换回原位置。启动后先检查原九项和账号访问。回退应用不涉及数据库操作。若将来开启档案，应另行停采并保留表、密文与审计资料。

保留现有视觉。后续设计涉及额度状态、通道、缺失历史、账户筛选、来源详情和模型状态。三栏、配色、Inspector、图表、可访问性、多尺寸和深浅外观待独立确认。未安装新依赖或收费服务。

### 验证命令与结果

所有测试只使用临时数据库与合成内容。主站分支、固定版原生覆盖使用不同数据库。下列最终命令均成功，退出码 0。两轮后端用例有重叠，不能合计。已停隔离 PostgreSQL，并解除临时 Web 依赖链接。

| 工作目录 | 命令或入口 | 结果 |
|---|---|---|
| 旧版 API 隔离副本 | `python -m pytest tests/test_native_*.py` | 52 通过 |
| api | `python manage.py migrate catalog 0107 --noinput` 再到 `0109`，然后 `python manage.py makemigrations --check --dry-run` | 仅隔离副本回退与前进，无待生成迁移 |
| api | `python -m pytest --reuse-db --tb=short tests/test_intelligent_*.py tests/test_stl_edge_free.py tests/test_stl4_assistance_receipts_20261024.py ../deploy/cloudflare/continuity/test_recovery.py` | 350 通过。初轮缺少独立依赖，补齐后一次模拟登录超时。复测保留原超时，后两轮通过 |
| api，合成环境开启归档 | `python -m pytest --reuse-db --tb=short tests/test_intelligent_*.py` | 328 通过，含故障恢复与路由预演 |
| 项目根 | `node --test deploy/cloudflare/worker-tests.mjs deploy/cloudflare/continuity/gateway.test.mjs` | 27 通过 |
| web | `node --import tsx --test --test-force-exit tests/intelligent*.test.mjs` | 27 通过 |
| 临时 Web 副本 | 按 package.json 的 prebuild 生成静态文件后执行 `vinext build`，用同锁文件的本地依赖，API 目标为无效测试地址 | 成功。原先跳过 prebuild 会缺少偏好设置生成文件。按 tsconfig.json 限定 Intelligent 目录相关文件并加载 Next 全局声明，tsc --noEmit 通过。全站类型检查因内存压力中止，未确认通过 |
| 项目根 | Python 内置 compile 检查改动的 25 个 Python 文件。原 build.py 输出新路径，执行 `codesign --verify --strict --deep` 和目录逐文件比对 | 通过 |
| Mac 原生 | `xcrun swiftc -swift-version 5 -target arm64-apple-macos14.0` 编译 Sources 中除 App.swift 外的文件及 tests/Decode.swift，输入合成快照 | 通过。另以临时离屏测试入口完成登录和档案查询 |

连续服务联调使用现有项目的 records-check.cjs、Miniflare 和本机浏览器。复查时 WEB 指向从这一工作树构建的临时 Web 副本，NODE_PATH 指向同锁文件的独立连续服务依赖。保留项目现有的构建与框架弃用警告。未覆盖全站所有测试、实际公网故障切换、真实书库写操作或最终视觉验收。
