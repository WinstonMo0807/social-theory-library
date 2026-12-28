## 2026 年 12 月 28 日　调度器联动

本机「本地模型」2.3 已由调度器项目备份旧版后安装，协议 21，保持 auto，独立 STL 测试页。书库每分钟在提交请求前发布等待状态，见[现场核对](weknora/READING_SCHEDULER.md)。不涉及生产切换。

## 2026 年 12 月 28 日　仅本机隔离任务

用户登录域已安装 `~/Library/LaunchAgents/local.winston.scheduler.stl-continuation.plist`。[查看、暂停和恢复](weknora/READING_SCHEDULER.md)使用同一隔离目录。没有替换生产服务、网页登录或原生应用。

## 2026 年 12 月 25 日　书库运行台理论核读试验

候选应用和原文资料在本机私有目录，未替换已安装版本。试验服务结束，生成模型已释放。保留旧程序、资料及回执，不切生产。参见[核验和回退](weknora/THEORY_WIKI.md)。

## 2026 年 12 月 24 日　仅隔离 Standard 已换程序

原路径已安装改版，原件另存。停机下实测原子回退并重装，启动进程核对一致。试后隔离作业及端口均已停。原生登录授权已使用一次。保留服务端原有会话记录，未刷新。未调整网页、生产、启动项或安全设置。见[恢复方法和实际状态](weknora/STANDARD_LIVE.md)。

## 2026 年 12 月 24 日　全馆研究任务

未安装的馆藏研究候选已通过签名和启动检查。包内受限入口使用私有试验快照，安装版不变。改版 Standard 健康检查前退出。原可执行文件、启动项、配置、权限和会话未调整，隔离依赖已停。生产保持原路线。见[核验记录](weknora/RESEARCH_TASKS.md)。

## 2026 年 12 月 24 日　编纂优先的 A—D 同题对照

本机隔离账号正常登录一次，首尾核过 640 份文档，原版服务已停。无安装、生产切换、权限更改或正式知识写入。新增程序限于试验。见[方法、结果与限制](weknora/PHASE8.md)。

## 2026 年 12 月 24 日　观点检索组件交换与编纂复用

本轮只读原索引和本机推理，复用既有 Standard 候选。内存压力触发后中止并保护断点。未重登隔离服务，未改动线上配置。1.6 候选包含 WeKnora 控制组件，本机安装包仍为 1.5。见[实测范围与限制](weknora/PHASE7.md)。

## 2026 年 12 月 24 日　分句条件与宽候选对照

隔离原版实测后已停。重排遇 4 级内存压力暂停，保留记录并增加持续采样。两轮检查 44 次仅一次 1 级，未进入改版完整构建。未替换服务、索引、认证或生产配置。见[同版试验和限制](weknora/PHASE6.md)。

## 2026 年 12 月 24 日　日常经验题的同版检索

本轮仅用已有隔离管理员正常登录一次。原版采集后已停，完整改版两轮启动检查均未满足内存条件。未替换安装程序、生产配置或索引，未更改权限。两个实验开关均关闭。 见[同版试验与恢复边界](weknora/PHASE5.md)。

## 2026 年 12 月 24 日　Standard 关键词与封题核查

正常登录一次，客户端不保存令牌，原版七项试验作业已停。上游检出目录和原服务程序均未更换。构建覆盖只在独立测试程序执行。没有部署、重建索引或更改权限。 见[结果和恢复边界](weknora/PHASE4.md)。

## 2026 年 12 月 24 日　Standard 公开样书在线续验

本次正常登录及隔离服务端原生会话登记已单独获准，客户端仅内存使用，未刷新。七项本机试验服务已停，程序退出。未更换安装包、改凭据权限或调整生产部署。先前等待登录的记录仅代表当时状态。 见[实测与恢复](weknora/PHASE3.md)。

## 2026 年 12 月 24 日　Standard 续验

沿用既有独立原生服务，三段各取 6 个样本，试验后全部停止。未重跑初始化，未签发新凭据，未改安全配置、安装应用或替换服务。正常登录会产生新令牌，整版写入等待授权。 见[记录与阻塞](weknora/PHASE2.md)。

## 2026 年 12 月 24 日　WeKnora Standard · 本机隔离候选

隔离候选只用回环地址和独立 launchctl 作业，未安装登录项或改现网配置。七项试验服务已停止，检索仍用原代。版本、脚本、备份和回退见[本机手册](weknora/RUNBOOK.md)。

## 2026 年 12 月 21 日　STL Intelligent 任务、问答和学术复核已上线

已验证数据库备份恢复与 0107 迁移，正式迁移只建任务表。沿用 --continuity 生成网关包，保留旧前端文件和所有绑定。先在独立端口预热和验权，网关暂时转发后再切换正式服务，最后恢复原配置。切换时 98 组首页与健康请求全部通过。临时发布授权已退出。回退时保留新增任务记录，按发布回执切换应用及对应版本。 见[发布与回退记录](stl4/STL_INTELLIGENT_RELEASE_20261221.md)。

## 2026 年 12 月 21 日　原书库已启用 Cloudflare 自动接管

原站保留四条分发路由，全站接管路由指向同一网关。正式发版用 deploy/cloudflare/prepare.py 的 --continuity 模式，保留 D1、原私有 R2、两个内部服务及专用密钥。旧四路由包仅限历史场景。Mac 原 Beat 每 120 秒检查。回退先核对写入权、挂起请求与本地回执，不得遗弃云端记录。临时授权已退出，独立 D1 同步复核成功。见[运行、验证与回退说明](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 21 日　原站在 Cloudflare 隔离验证

本轮只在临时隔离环境部署原站入口、目录、记录、Web、D1 和私有 R2。云端验证使用临时授权、独立密钥及合成身份，源站故障由隔离入口模拟。正式路由、正式进程及 R2 容量规则未改。待办包括生产凭据处置、专用长期授权、准入与编辑通行密钥、流量及恢复验证。不得把试验入口、临时凭据或故障模拟逻辑带入正式发布。见[本次验证与限制](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 20 日　原站离线读写与断电接管（本地候选）

未部署。新候选使用更新后的独立 D1 表和触发器，登录验证材料与记录分开加密。Mac 需配置明确准入的账号范围，普通密码登录另需独立密钥。入口与记录服务、原 Web 构建、调度进程及轮换任务须配套。只完成本地编译、试打包与隔离演练。正式切换前需要核验账号与数据范围、实际云端费用、撤权、恢复及回退，并取得最终确认。见[实现、边界与验证记录](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 20 日　原站重启后的同步与切回（本地候选）

新增源站 API 可选 STL_CONTINUITY_BOOT_REPORT，指向与任务相同的本机开机报告。受管同步使用已有 R2 中转队列。Mac 使用 beat-lan 和 r2-staging，后者取 ingestion 角色配置。独立队列演练通过，生产进程、配置、路由和数据未变。见[复核记录](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 20 日　原站自动同步、切回和 R2 共用（本地候选）

候选调度器读取私有 STL_CONTINUITY_SYNC_FILE 后才投递任务。应先统一轮换、上传和同步进程的 R2 容量规则，核对其他桶用量，再配置新 D1、原站入口和内部服务。Mac 开机报告与公网就绪探测只读通过。D1 安装及 R2 写入限本地模拟器，未向云端部署，未改生产调度、路由和系统服务。见[规则与验证记录](../deploy/cloudflare/continuity/README.md)。

## 2026 年 12 月 18 日　归档 12 月 17 日公网运行版本

正式版于 12 月 17 日切换。API 和 Web 对照已发布包核实，Cloudflare 两个 Worker 分别保留文件分发和助手推理职责。仓库不收录运行凭据、部署授权、数据库或构建产物。

## 2026 年 12 月 17 日　STL Intelligent 成稿查证与指定书目对读已上线

上线 `09dfedde`，更新三个 API 模块和 Web，保留旧指纹文件。未修改数据库、后台任务、NAS、R2 或 Cloudflare Worker。私有发布目录 `intelligent-harness-20261217-2112`。回退时先核对后续变更，保留当前指纹资源，按网关切换流程恢复 previous-dist，再按本次清单运行 switch-api.py rollback reload。健康检查切换中一次 502，随后连续 25 组通过。详见工作区 `audit/STL_Intelligent_助手演示_20261217/正式上线/上线与上下文复核.md`。

## 2026 年 12 月 17 日　STL Intelligent 原版浮窗已上线

正式切换已完成。独立 `stl-intelligent` 版本 `d10c8c4f-0d46-482d-9fc9-c2868303fcfc`，签名仍由服务器处理。API 只更新校验清单内 20 个 Python 模块。Mac 的普通 Celery 工作进程接收 `catalog.intelligent_queue.tick`，Beat 的现用白名单新增此任务，已核实空队列调度及执行。Web 经临时服务切换，保留旧指纹资源，网关配置已恢复。既有发布与索引恢复代码、肖像样式、R2、NAS、上传和 `stl-library` 版本保留。没有数据库迁移。

回退资料在 Mac 私有目录 `intelligent-rollout-20261217-1747`。先暂停新批次，恢复旧 Web，再按清单恢复 API 和调度，确认普通队列空闲后重载，必要时回退签名 Worker 到 `bd819c76-0949-437c-b6b2-e25465eca9a4`。保留共用额度账本、批次及密钥。备份和可选版本已核对，未实际回退。详见工作区 `audit/STL_Intelligent_上架与策展设计_20261217/正式上线/上线与回退.md`。

## 2026 年 12 月 17 日　STL Intelligent 原版界面与上线前复核

未部署，未推送。运行中 API 目录缺少新版 intelligent_views.py。独立候选已补收现有上传并发和续传代码、两项测试、边缘资源打包脚本及轮换管理命令。打包中使用占位桶名，仅验证两份 Wrangler 本地构建。不要把打包结果用作正式配置。获准后按 [原回退顺序](stl4/STL_INTELLIGENT_20261217.md) 处理。先核实 Workers Free、模型价格、共用计量目录和签名，再验证正式版降级路径、同一草稿与发布阻断和读者权限。保留原有上传、R2、NAS 和数据库设置。

## 2026 年 12 月 17 日　STL Intelligent 逐页实走和五套离线界面

本地候选和样稿未部署。只在隔离环境构建、遍历管理入口，使用单独的测试数据库。Wrangler 授权可用，通过本地签名模板和真实 REST 推理核对公开或合成样例。没有修改正式数据库、R2、NAS、Worker、DNS 或阅读权限。隔离 Web、API 与 PostgreSQL 已停止。 [查看验收范围](stl4/STL_INTELLIGENT_GUIDE_20261217.md)

## 2026 年 12 月 17 日　STL Intelligent 外发修复与策展复测

本轮只建立独立本地检查点。线上 Worker、Web、API 和任务服务未更新。没有变更数据库、R2、NAS、上传链路或阅读权限。Wrangler 在隔离目录完成授权与续期，使用本地候选 Worker 和测试适配器调用 Workers AI 的真实 REST，仅合成资料。没有保存密钥到仓库。用户要求暂不上线，本记录不构成发布许可。[复测与限制](stl4/STL_INTELLIGENT_GUIDE_20261217.md)

## 2026 年 12 月 17 日　STL Intelligent 分栏核对与选材

仅本地开发，未更新正式站。部署前必须验证账户免费条件、新提示和权限，先更新独立 Worker，再同步切换 API 和处理特别策划等任务的执行进程，最后更新 Web。旧任务进程不应接收带 cloud_titles 的新请求。回退时先停新入口并处理原请求回执。[逐项范围、测试与未完成项](stl4/STL_INTELLIGENT_GUIDE_20261217.md)

## 2026 年 12 月 17 日　STL Intelligent 开发候选

开发候选尚未上线。获批后先更新兼容手选书目行的独立 Worker，再切换 API、普通 Celery 与 Beat，最后更新 Web。复核免费套餐、共享额度账本及部署环境中的 Crossref、Open Library 请求，检查签名预填、撤销和人物核对。无需数据库迁移。保留原读取、上传、索引与回退路径。[功能、额度与验证记录](stl4/STL_INTELLIGENT_20261217.md)

## 2026 年 12 月 13 日　小页识别、检索限流与当前修订

正式站已更新。小幅扫描页按长边至少 2048 像素渲染，旧正文和人工校对未重跑。封面与头像、账户状态、检索首批、轮询分开限流。当前版本检索就绪状态按 Discovery 回执计算，未回填旧字段。[部署及复测](stl4/READER_REPAIR_20261213.md)

## 2026 年 12 月 1 日　4.1.3 · Mac 观点检索

网页使用登录读者的 first-page 创建接口。首批原文就绪时返回 HTTP 200，等待时返回 202 和同一记录的位置。Nginx 对有结果的响应启用压缩。旧接口仍供原有调用方使用。Mac 维护脚本的改动保存在 deploy/macos/query-worker.patch，只调整 query 的 Celery 进程数。发布时让正在运行的检索池增加一个进程，索引和上架服务继续运行。[本版实测](stl4/RELEASE_4_1_3.md)

## 4.1.2 检索结果传输与学者页

Mac 的 API 进程从 api 工作目录读取 gunicorn.conf.py。Nginx 在观点检索会话及上下文的读取地址启用 JSON 压缩。发布时先检查 Nginx 配置，再平滑重载 API 和 Nginx，并更新网页构建。可从已验证的读者会话查看 Content-Encoding 和 Server-Timing，通过原页链接核对版本与摘录。[复测与发布记录](stl4/RELEASE_4_1_2.md)

## 4.1.1 读者接口与公网 MCP

公网流量经 Mac 隧道进入站点。Nginx 将公网策展 MCP 转到独立的回环监听器。读者模型经 Django 的只读接口查馆藏，两者分别校验凭证。读者权限、馆编选读和章节标注见[本版记录](stl4/RELEASE_4_1_1.md)。

## Mac 正式站的发布和检索调度

正式站 Celery Beat 使用仓库中的 `deploy/macos/public_scheduler_settings.py`。启动时将该模块所在目录和正式 API 加入 Python 导入路径，并以 `public_scheduler_settings` 作为 Django 设置模块。11 月 30 日核实 launchd 的 Beat 已运行，配置为登录时启动、异常退出后重新启动。五类调度均有 worker 消费日志。58 个现行发布事件、175 个当前 Discovery 来源任务均完成，公网普通读者查询覆盖 58 册。回退版本后，投影恢复服务将待办指向当前公开修订。待该修订投递完成，且较新的修订都已退出使用，发布服务才校正汇总状态。

## 4.1.0 正式环境

书库公网通过 Cloudflare 隧道转发给 Mac。当前发布、工作进程与检索设置见[4.1.0 发布记录](stl4/RELEASE_4_1.md)。以下按日期保留历次变更。

## 2026-11-15 导航修正Web发布

2026-11-15T13:38:54+08:00上线social-theory-library-web:4.0.0-20261115-navigation-search-web-r2，sha256:8b89e98a2cfe0bd87a21fdef95cda9623fbeaa372e56296968843a92b372130d，源码6a2facae84780b8b47ed9bdcebae0aa062b8f1e3。发布目录/volume2/library/stl-releases/20261115-navigation-search-r2。活动Compose仅在当前J/K与香港回源overlay后追加web.image；API/数据库/网络配置保持。3210运行文件与107其他容器核验通过。私有recovery/rollback.py可回到326b8e1a8a02，检查活动指针和当前镜像后才执行；旧镜像、环境、配置及已完整校验的备份证明保留。

## 2026-11-15 J/K 动效Web发布

2026-11-15T02:25:22+08:00上线social-theory-library-web:4.0.0-20261115-brand-jk-web-r1，sha256:3a765e1d5a469bd3ba25671f7f634073a47822d94ff1b3e3368a83858746c003。源码2f00473a8f6ec5c98b14bc06657f2b9a42ab1400，父版本c9ac4fb0。发布目录/volume2/library/stl-releases/20261115-brand-jk-r1；活动compose-command.json沿原位置，在最新香港回源/CSS发布的参数后仅附加本轮Web image overlay。API仍17204310147b，隧道、DNS、edge配置及其他容器保持。3210运行文件哈希与107非Web容器核对通过。

恢复入口为本轮recovery/rollback.py，回到ceae47ee0972并保留现有网络overlay；脚本检查活动指针和Web镜像，拒绝覆盖更新的发布。源码、镜像、配置与完整数据库备份证明均保留。本轮没有数据库/schema/后台任务变更。

## 2026-11-14 香港隧道与CSS/字体/演示优化

网络20261114-edge-egress-r3于19:34:17生效，Web20261114-edge-css-r1于19:38:38生效。当前Web sha256:ceae47ee09725e800057485ce50c106f80e916c4216c17ca11b27cdcb8d906c3，API仍17204310147b。活动compose-command.json沿原位置，保留前一轮library-reader-r3和新增网络overlay；107其他容器保护、3210文件哈希及备份归档全量校验通过。Nginx配置SHA仍6b38fbebda02，仅reload重解析Web地址。

stl_tunnel_egress为内部桥，172.29.0.0/24；仅cloudflared与原mihomo网关相连。守护部署于/volume2/library/stl-network/tunnel-egress.py，systemd stl-tunnel-egress.timer每15秒检查，/run/stl-tunnel-egress/state.json保存非凭据状态。主连接同原镜像改QUIC，stl-tunnel-direct-fallback是同既有隧道配置的停止态HTTP2备用；禁止将token提交。token轮换时两者需同步更新。

--direct可立即选择原路径，--retry可在修复出口后重新尝试香港。故障回退和恢复已实测，正常4条HKG、healthy、备用停止。未修改代理allowlist、DNS、安全校验、业务库或主机默认路由。常规完整回退先20261114-edge-css-r1/recovery/rollback.py，再20261114-edge-egress-r3/recovery/rollback.py；紧急仅回退网络可保留后来Web版本。私有配置、旧镜像、数据库恢复入口保留，不删除卷。详细证据和限制见stl4/EDGE_CSS_PERFORMANCE_20261114.md。

## 2026-11-14 E/C/B前端最终发布

19:17:12 +0800最终Web镜像social-theory-library-web:4.0.0-20261114-library-reader-web-r2，sha256:2dfd93c2864b134a0310e8f1cb27d7fcd464b27022b518d0d70ca3ee00b41835。源码926b0aeb34ce/435ca27c3f01。实际成功发布目录/volume2/library/stl-releases/20261114-library-reader-r3，活动compose-command.json增加该目录release.compose.json，回退脚本recovery/rollback.py。复用已验证r2镜像，目录r3表示一次新的运行基线。

首次19:09发布7dd9d189160e；第一次补发因检测到另一操作重建cloudflared而保护回退到初发Web，再以最新基线成功。最终3202运行文件匹配，7个HTTP入口200，107其他容器保持；edge配置SHA6b38fbebda02不变。API仍17204310147b，不改数据、schema、隧道或DNS。完整备份文件按字节数/SHA/原完整归档读取证明复核，回退只替换Web并保留当前数据。新L7方案仅本机比较，不是生产随机标识更新。

## 2026-11-14 公网链路与欢迎页预取版本

13:32:21 +0800发布Web bebeb7feca02和首页范围gzip；13:43:05补发Web social-theory-library-web:4.0.0-20261114-welcome-prefetch-web-r1（sha256:774699aaabd4ecd67c2828d8b3c12fdf1eb2674fd22228ee3b2ac966b4576be2）。API仍sha256:17204310147baffc36eb8409314fd0f396d577713380d10d59aeb50842047bea、原CPU1核/shares0。无schema或worker变更；CPU对照曾同镜像重建API以精确恢复shares，详报告。

活动指针仍/volume2/library/stl-releases/20261107-r1/public/compose-command.json。源站gzip仅/api/catalog/home/；持久化模板为20261107-r1/public/deploy/nginx/default.conf.template，容器/etc/nginx/conf.d/default.conf由envsubst生成，两个位置同步且nginx -t/reload通过。配置SHA6b38fbebda02，no-store/鉴权/原有限流保持。

本批目录20261114-network-contention-r1和20261114-welcome-prefetch-r1各保留完整备份验证、源码镜像与版本保护的recovery/rollback.py。先回退welcome-prefetch的Web，再按需回退network-contention的Web+模板/生成配置；都不删除数据。两批3185文件哈希通过，106其他容器保持，最终6入口200。源码ce7bde20/a10d154c，最终Git回执见output/network-contention-20261114/final-receipt.json。

## 2026-11-14 内容增长与查询性能版本

2026-11-14T04:58:15Z仅替换API/Web。API为social-theory-library-api:4.0.0-20261114-growth-performance-api-r1（sha256:17204310147baffc36eb8409314fd0f396d577713380d10d59aeb50842047bea），Web为social-theory-library-web:4.0.0-20261114-growth-performance-web-r1（sha256:545f7734273217c8c30e7106a15693948e507b12d9e643c8144732c3ae9f5529）。10份API与3184运行文件哈希一致，105其他容器保持，无schema迁移或worker更新。

发布目录/volume2/library/stl-releases/20261114-growth-performance-r1，活动compose指针仍20261107-r1/public/compose-command.json。当天完整备份重新验SHA，recovery/rollback.py带活动版本保护，仅回退API/Web保留数据。发布后沿既有服务为3张主图增6张小图，原件/主图SHA保持；回退不需删除小图。源代码07e53659，最终Git回执见tmp/growth-performance-20261114/final-receipt.json；公网与权限验证见stl4/GROWTH_PERFORMANCE_20261114.md。

## 2026-11-14 Cloudflare业务性能版本

2026-11-14T04:24:06Z只替换API/Web。API镜像social-theory-library-api:4.0.0-20261114-cloudflare-business-api-r1（sha256:003be31e445555fe7c0d3e30ab967317705675931d25dcd3ee510806acb700f0）；Web为social-theory-library-web:4.0.0-20261114-cloudflare-business-web-r1（sha256:29a4a355ce500f523ffad433acb5750f6e64676244fe49fdca9aa848882d5163）。2份API源码与3184运行文件哈希一致，105其他容器保持。无schema迁移、媒体改写、worker更新、DNS或Cloudflare配置变更。

活动入口仍/volume2/library/stl-releases/20261107-r1/public/compose-command.json，追加/volume2/library/stl-releases/20261114-cloudflare-business-r1/release.compose.json。该目录recovery/rollback.py有活动版本保护，恢复旧API/Web并保留当前数据。当天完整备份重新验SHA。显示偏好内联源码由prepare-performance-assets.mjs生成，generated.ts不进Git；runtime-config保持no-store。公网/内网匿名PDF各3种URL均401/private/no-store，公网DYNAMIC；API不强制缓存。源码12f0cd09，最终Git回执与详细限制见stl4/CLOUDFLARE_BUSINESS_PERFORMANCE_20261114.md。

## 2026-11-14 Web性能发布与代理协议

现用Web镜像social-theory-library-web:4.0.0-20261114-network-web-r2（sha256:10a38bf0337d5828530363cd92c36698a15b6e628d6f2ce8eca7f2a77e80aa68）。构建会生成静态br/gzip、响应图片、字体内容哈希副本及派生字体CSS；运行配置不预压缩。源文件及许可证保留，生成产物不进Git。正常使用package.json的prebuild/build流程，不跳过prepare-performance-assets。

compose.public.yaml为Web设置VINEXT_TRUSTED_HOSTS=${LIBRARY_DOMAIN}。生产Web无宿主机发布端口，仅在既有backend网络由edge访问；edge按公网/内网入口设置X-Forwarded-Proto。该白名单让Vinext保持公网HTTPS登录跳转，拒绝外国X-Forwarded-Host；内网HTTP仍正常。若改变Web暴露方式，必须重新审查代理信任，不能把这一设置复制到不受控直连服务。

本次替换Web，随后补单一代理环境变量和edge转给Web的一行协议头；API所用library_forwarded_proto规则保持，API、worker、数据、DNS与隧道未变。完整备份SHA复核，两个代码发布及配置发布各自保留受保护的旧compose命令和回退脚本。活动配置入口仍为既有20261107-r1/public/compose-command.json。具体回执见stl4/FRONTEND_NETWORK_RELEASE_20261114.md。

## 2026-11-14 S4 公网发布

最终Web：`social-theory-library-web:4.0.0-20261114-s4-web-r9`，`sha256:796503b4b14a690668c282182f76c7ddf6eab0244c15421b912a73f11b3b2b9e`，时间 `2026-11-14T03:59:27+08:00`。API为`200d52cae66c`，普通worker为`d1711e519d36`。只更新这三角色，未迁移数据库；Web最终校验1891文件及106个受保护服务。回退入口 `/volume2/library/stl-releases/20261114-s4-research-r1/recovery-web-r9/rollback-web.py` 恢复r8；此前r8/r7/r6/r5到r2、首次三角色恢复链保留。完整备份与详细验证见 `docs/stl4/S4_RESEARCH_RELEASE_20261114.md`。

## 2026-11-13 最终公网与 main 回读

本轮阅读器与加载修复已于13:59:59 +0800上线。同期检索追加读取预算后，14:11:21 +0800最终Web为viewpoint-web-r4（sha256:8810070bb92af9e6dcf0b97e5960c8b1d91fc42bc8f88fe10f8e031dfcfdf73c），以本轮reader-b-loading-r1为底层，保留本轮全部13份源码。独立回读1866个构建文件哈希一致，runtime-config由启动入口生成；五入口200、106其他容器保持。API未被本轮改写。main已推送bfb55957并核对远端相同SHA，本条为其最终回执补记。原两项暂存、共享HEAD及其他未提交内容保持。Mac架构迁移未开始。详docs/stl4/READER_B_LOADING_20261113.md。

## 2026-11-13 B 版阅读控件与等比随机加载已上线

B 版短把手、整块标题拖动、双页码同排、上方复位及账户本机位置记忆已实现；L5/L6/L7每次加载随机，首屏HTML即带动效，Logo与双线/书签使用同一SVG按容器等比缩放。定向检查、类型与构建、本机真实PDF、刷新/返回记忆和复位、1280/390px布局均通过。13:59:59 +0800发布reader-b-loading-r1，1867运行文件一致，106其他容器保持；外网首页/账户/检索200。公网阅读会话已退出，未声称本轮登录后的公网操作复测。main合并树类型检查通过，Git推送收尾中。详docs/stl4/READER_B_LOADING_20261113.md。

## 2026-11-13 brand-annotations-r1 当前公网Web

NAS回执 2026-11-13T03:57:17Z 完成Web-only更新，镜像 sha256:015d463fd71bfe4e681d66d217c88777178effa3082020968eaf330ed79b2626。API继续使用reader-unified-r3，未迁移数据库或重启任务服务。1866运行文件哈希一致，runtime-config原样保留；ready/home/admin/explore/original/account均200，106其他容器身份、配置和启动时间不变。

发布目录/volume2/library/stl-releases/20261113-brand-annotations-r1；活动compose-command追加web.compose.json。恢复脚本recovery/rollback-web.py只切回先前Web，带活动版本保护，不回灌数据库。沿用reader-unified-r1已完整读验的252637363字节数据库备份并重新核对SHA256。详stl4/BRAND_LOADING_ANNOTATIONS_20261113.md。

# STL 部署与运行入口

当前运行说明在[架构文档第13章](architecture/13_DEPLOYMENT_AND_OPERATIONS.md)，当前镜像与版本证据在[审计基线](architecture/AUDIT_BASELINE.md)。本页保持既有文档链接有效，不再复制第二份会漂移的部署手册。

- [本地运行：环境、Compose、依赖与启动边界](architecture/13_DEPLOYMENT_AND_OPERATIONS.md#本地开发入口)
- [生产拓扑：Cloudflare、Nginx、NAS与同一业务环境](architecture/13_DEPLOYMENT_AND_OPERATIONS.md#生产部署拓扑)
- [运行架构：网络、容器角色、按需重任务与存储](architecture/02_RUNTIME_ARCHITECTURE.md)
- [OCR与派生索引](architecture/10_ASYNC_TASKS_AND_OCR.md)
- [发布、备份和恢复所需事实](architecture/13_DEPLOYMENT_AND_OPERATIONS.md#发布与恢复必须记录的事实)
- [实际完成的检查与未覆盖范围](architecture/VALIDATION.md)

基础Compose是本地环境入口，不是当前NAS的完整部署清单。生产观察到累计27层配置覆盖；旧tag、目录名或单个文件不能代表实际运行版本。Web、API、worker、OCR、模型与索引必须分别核对。

本轮只提交代码整合和文档。生产切换、数据迁移、密钥配置与恢复操作不在本轮范围，不能直接把README示例命令用于已有生产库。

早期Paddle离线依赖、旧部署形态及历史操作说明仍可在 [Git 历史快照](https://github.com/WinstonMo0807/social-theory-library/blob/315a3c48442afc9cafc79718c152e5e70352b13f/docs/DEPLOYMENT.md) 中查看。使用前须按当前源码和实际环境复核。
