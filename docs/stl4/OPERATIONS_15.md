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
