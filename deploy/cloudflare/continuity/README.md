# 原站在 Mac 与 NAS 离线时的运行验证

2026 年 12 月 20 日。**本地候选，未切换正式站。** 读者和编辑仍在 `books.winstonmo.com` 使用原网页。路由分发位于 [library.mjs](../library.mjs)，复用[原站 Web](../../../web/) 构建、账号 ID、阅读器、馆藏编辑器和保存接口。设备离线指馆方 Mac 和 NAS 都关机，访客仍能上网。

## 当前候选　原站普通登录、读者操作、编辑草稿与断电接管

本节覆盖下方早期演练中关于登录、读者记录、简介草稿和重建空档的旧结论。开发与验证仅在隔离环境进行。没有迁移正式账号、笔记和馆藏，没有创建云资源或切换生产流量。

| 场景 | 已在本地验证 | 使用边界 |
| --- | --- | --- |
| 读者登录 | 原登录页可用用户名或邮箱和原密码。核对了原站默认 Argon2id 和旧 PBKDF2-SHA256、空格和中文密码、错误密码、重放、限流、续期轮换、改密失效 | 仅显式选择的有效普通读者。编辑和管理员使用事先绑定的通行密钥。注册、找回、改密、账号设置、访客记录转存等待设备上线。切回需重新登录 |
| 阅读与读者中心 | 按文献授权读取原 PDF、分页与笔记。支持进度、文献收藏和取消、阅读历史、书签增改删、笔记和高亮划线增改删、标签、按书分组、笔记检索和原页链接。关闭保存历史后不记历史，阅读进度仍可用。笔记删除沿用原站关联处理及删除回执 | 限已同步且有权限的阅读文件。读者中心复用现有栏目。书单、主题收藏、计划、私人研究、独立下载授权、跨资料批量导出和书签直接转笔记等仍需馆内服务。没有对原站所有入口逐项验收 |
| 编辑 | 从原馆藏搜索进入有权限的版本。书目和出版信息可接续保存，回传前复核角色、文件修订、字段锁和工作台版本。读者、降权编辑、锁定字段、旧版本和越界字段被拒绝 | 可改题名、副题名、原题名、规范题名、语言、原文语言、简介、出版社、出版地、年份、版本标签、期刊名、卷、期、页码。按同步时的题名及版本查找。只保存草稿，确认、发布、锁操作、人员关系、知识、文件和智能处理仍需馆内服务 |
| 同步中断 | 模拟刷新题名时失联、上传个人记录时断电、新请求在切回前抵达、D1 已提交但 Mac 未收到回执。中断期间可读上一份完整数据并保存书签，恢复后可补收、更新和切回 | 可能短时缺少最近一次尚未同步的修改。下架、删除、撤权、隐私变更和写入结果不明时优先保护数据。无法核对的写入、过期或初次尚无完整数据时不承诺接管 |

### 账号和私有数据

- 沿用本页下方配置，使用全新隔离数据库。启用密码登录时为 Mac 私有配置加上 `password_actors` 数字 ID 数组，实际范围限 `actors` 中符合条件的读者。另设独立、随机、Base64 编码的 32 字节 `login_key` 和内部记录服务的同值密钥 `LOGIN_KEY`。与 `RECORD_KEY`、通行密钥绑定密钥和 Django 签名密钥分离。未配置的账号不能凭密码离线登录。
- [本机提取](../../../api/distribution/continuity_login.py)和[浏览器证明](../../../web/lib/continuity-login.ts)使用原站密码派生参数，支持 Argon2id v19（102400 KiB、2 轮、并行度 8）和 60 万至 500 万轮 PBKDF2-SHA256。浏览器按需加载 [hash-wasm](https://github.com/Daninet/hash-wasm) 或使用 Web Crypto。[验证端](reader-login.mjs)采用参考 [SCRAM](https://www.rfc-editor.org/info/rfc5802/) 的双向证明，包含自定义参数，尚未独立安全审查。通行密钥另走原验证流程。120 秒挑战仅使用一次，十分钟每个登录标识最多发起 8 次、每个来源最多 30 次。
- D1 保存标识摘要、盐、计算参数和加密的验证材料。原密码和 Django 密码字段不上传。标识摘要可以通过猜测已知邮箱进行比对，验证材料和密钥仍属敏感数据。记录服务具备解密能力。旧密码、撤权和保存偏好的变化须等 Mac 能联系云端并执行同步后才能获知。
- [个人快照](../../../api/distribution/continuity_snapshot.py)按账号加密，指针随账号更新。书目授权维持独立，翻页不再为每本书重写个人记录指针。每个账号的每类快照上限 1,000 条，明文合计限 4 MiB。每类待回传最多 1,000 个不同记录位置，每部作品最多 100 次待回传草稿。请求体最多 32 KiB。超限拒绝相应操作或换版，监测同步停滞。日志保留完整的操作顺序，展示只取对应记录的最新版本。
- [云端读写](reader-operations.mjs)和[本机回传](../../../api/distribution/continuity_reader.py)均核对归属、授权和版本。本机与云端已分别修改同一条书签时，保留本机值和云端密文，停止推进回传游标，需核对冲突后才能继续切回。未做自动覆盖或冲突合并。

### 隔离复核

2026 年 12 月 20 日在独立 Git 文件树复核。用原 Web 构建、本机 Miniflare、临时 PostgreSQL、仅监听本机套接字的 Redis、合成账号和资料。19 日的无凭证网页采集重新渲染。未对正式服务断电。

- [同步演练](test_sync.py)及相关回归 74 项通过，独立 Worker 13 项、前端会话等 49 项通过，相关组件类型检查和 Web 构建通过。队列两次由独立进程读取并确认暂停。登录浏览器检查使用 Edge、真实表单和合成 Argon2id 读者。读者从登录进入读者中心，打开笔记、修改、重载并回传。普通编辑的浏览器演练使用预置测试会话，从馆藏搜索进入版本、修改题名、刷新并回传。通行密钥绑定及重新登录另由虚拟验证器演练。
- 131 份 HTML 和 130 份 RSC 核对通过。独立文件树首轮发现主题日期的 React 418，补入工作区已有的学者与主题三处上海时区修正后复测通过。8 页抽查，107 次图片请求，未见破图，浏览阶段模拟源站调用为零。31 次非成功响应涉及未登录身份和续期 401、探索预取 503、实时文章评论 404。
- 四项 Wrangler 试打包均通过。入口、目录、记录和 Web 服务压缩体积分别为 3.87、1.10、100.71、2328.28 KiB。客户端 1,763 个文件。此次目录与页面 752 个地址、656 个去重对象、52,606,117 字节。沿用 1 GB 中转和 6 GB 热门保底，未增加云服务。按实际 R2 盘点、D1 读写行数、Worker 请求量和 CPU 判断费用。尤其要实测大账号解密与原站动态页面能否满足 [Workers Free 的 CPU 限制](https://developers.cloudflare.com/workers/platform/limits/)，以及低内存手机上的 Argon2id 可用性。

## 12 月 20 日早期复核（历史记录）

| 用户操作 | 此次在隔离环境完成的验证 | 边界 |
| --- | --- | --- |
| 访问原站 | 读取 19 日无身份信息的公开采集，重新构建并核对 131 份 HTML 和 130 份 RSC。自动切换后浏览阶段没有请求源站。Edge 抽查 8 页、翻页和题名查找，未见破图 | 完整联合测试里匿名身份和续期返回 401，探索预取返回 503，实时文章评论返回 404。未验收所有筛选、子栏目与辅助接口 |
| 重新登录 | Django 测试库密码登录按选择签发凭证。Edge 用虚拟验证器完成绑定，清除 Cookie 后从书目页登录弹窗和编辑登录页进入原账号。普通登录无绑定凭证。过期凭证、错配会话、跨源和重放均拒绝。过期续期、轮换、退出和停用凭证通过 | 密码登录由隔离 Django 测试客户端实调，浏览器端重放该响应和 Cookie，其余通行密钥交互经过本地 Worker。未用真实硬件或真实密码。在馆内离线前须绑定，尚无离线密码登录、注册、重置或跨设备验证 |
| 阅读和笔记 | 未登录不能直接读取受限合成 PDF。获授权后书目页显示阅读入口，点击进入原阅读器，分段返回 206。读回加密既有笔记、标签、书签和两条新增笔记。撤销后入口消失、文件拒绝访问 | 仅合成双页材料。历史快照限每人每文件各 1,000 条笔记及书签，合计正文最多 1 MiB，另限 100 条新增批注。未实现书签写入、删除、阅读进度、个人中心和独立下载授权 |
| 编辑和回传 | 有编辑权限的合成管理员账号从原界面改简介。三次改动与两条新增笔记在本地 D1 加密保存。冲突拒绝覆盖，故障后两条已提交记录保留，恢复补齐剩余三条，再次拉取为零。旧笔记保留，正式书目未变 | 仅书目简介草稿，其他字段、确认、发布和部分后台接口未支持。D1 查询的网络端由模拟传输层返回真实本地演练密文。Celery 任务本机直接执行，未运行生产调度器、持续停机或实机重启测试 |

## R2 动态共用规则

按十进制 GB 记账。[原有轮换器](../../../api/distribution/edge.py)继续管理全站热门副本。[同步器](../../../api/distribution/continuity_storage.py)只负责保护离线必需文件、预留换版空间及回收自己的旧对象。两者使用同一个私有桶、同一把 Mac 文件锁和[同一份容量计算](../../../api/distribution/edge_budget.py)。现网原设置为中转 1.98 GB、热门 7.95 GB，本表是候选规则。

| 用途 | 预算 | 取舍 |
| --- | ---: | --- |
| 上传中转 | 1 GB | 单独保留。按实际对象、未完分片及数据库预约核对，无法核对时暂停新中转。超过上限可用原书库中转 |
| 离线必需 | 最多 3 GB | 先扣其他桶和安全余量，再算新旧两版并存的去重峰值。超出时停止这次更新，保护已有文件，不自动扩大到热门保底 |
| 可轮换热门 | 6 GB 保底，最多 9 GB | 可借用剩余离线额度。热门上限等于 9 GB 减其他桶预留，再减实际离线占用与换版预留两者较大值。中转空闲时也不外借 |

- 同一份 PDF 同时命中热门和离线时，按 SHA 和大小共用一个 `reading-v1/<sha>.pdf`。它可以加速在线阅读，在容量里只算一次，离线仍需时即使热度降至零也不能淘汰。不同字节的 OCR、带书签版本和标准 PDF 分开计量，不能互换。保护文件与授权分开，持有文件不产生阅读权。
- 在线分发仍由原 Django 逐次核准，包括海外分段读取。热度仍取近 14 天，7 天衰减一半，按每字节热度排序。已有文件权重乘 1.25，合格 OCR 和派生件乘 1.2。原任务每 30 分钟轮换，每轮最多新增 4 个。已无离线用途的旧 PDF 交回原轮换器。
- 当离线从 1 GB 增至 2 GB，热门可用上限从 8 GB 降到 7 GB。同步器先写保护和预约清单，再由原轮换器提前执行一轮。下次同步重新盘点后才继续。若仍有未完分片或空间不足，等待后续重试。其余离线文件放在 `continuity-v1/<sha>`。旧对象至少保留 24 小时，只在本机回执匹配 D1 当前版本、用途已解除且归属和摘要匹配后清理。保护清单丢失或出现未知前缀时停止轮换。没有清理原件或中转文件。
- 另有手工固定清单 `STL_CONTINUITY_PINS`，默认关闭。自动模式按准入账号和在架版本生成保护清单，无需启用手工清单。不同管理方式不要混用。所有读写进程须先升级至同一容量规则，旧轮换器不能和新版写入器同时运行。

### 容量实测与费用边界

12 月 20 日只读盘点现用桶，3 份阅读副本共 46,064,466 字节，中转和未完成分片均为零。其中仅 1 份与在架标准 PDF 的摘要和大小都一致，可少传 15,406,800 字节。未盘点账号内其他桶。按全部标准 PDF 都纳入离线范围估算，实际只同步明确准入的账号可读的版本。

| 项目 | 数量 | 字节 |
| --- | ---: | ---: |
| 本机在架标准 PDF，读取数据库中的大小和 SHA | 58 份，58 个 SHA | 1,593,418,271 |
| 本机只读事务，按阅读接口编码正文、页码、版面和文字定位 | 23,462 页，781 包 | 277,985,384 |
| 19 日匿名采集在本机重渲染，含页面、导航响应和图片 | 752 个地址，656 个对象 | 52,606,144 |
| 已量三项合计 | | **1,924,009,799** |

尚未计入每份阅读清单、编辑工作台、个人历史、换版时尚未回收的旧对象及其他桶。三项合计之下，离线约余 1.076 GB，热门可用上限约 7.076 GB。该数值随新旧文件重叠与其他占用变化。原 Web 客户端依赖走 Workers 静态资源，操作日志和授权表在 D1。此次只在内存汇总实际分页字节，没有将馆藏、分页、账号或私人笔记传到云端。

[Cloudflare R2 Standard](https://developers.cloudflare.com/r2/pricing/) 每月免费 10 GB-month，按每日峰值的月平均计量。A 类和 B 类分别每月 100 万次及 1,000 万次。上线前应按同账号其他存储的峰值和余量配置 `STL_CONTINUITY_OTHER_BYTES`，默认 0，按字节从离线预算扣减。Mac 的 32 天请求账本只管经过本机的请求。Worker 读 R2、其他应用和其他桶另计。[D1 免费用量](https://developers.cloudflare.com/d1/platform/pricing/)包括每天读 500 万行和写 10 万行，授权及索引只更新有变化的行。[Workers Free](https://developers.cloudflare.com/workers/platform/limits/) 的每日请求和 CPU 限制仍须做真实负载测量。不能据本地容量推断整个账号一定免费。

## 自动同步、接管与切回

1. 同一域名入口使用 `STL_RECORDS_MODE=standby-rehearsal`。Mac 原调度器可选每 120 秒投递[同步任务](../../../api/distribution/continuity_sync.py)，同一配置只容许一个任务执行。先核对账号状态、版本号、能力、个人保存偏好和允许阅读的文档。发现权限收窄先停用旧权限，再处理较慢的文件同步。文档下架和停用账号在回传前也会复查。
2. [同步内容](../../../api/distribution/continuity_export.py)沿用原站公开接口、前端构建、在架修订、阅读接口与馆藏编辑器。目录使用相关记录数和最新更新时间检测变化，每日重新采集。分页按大小和最多 32 页分包，复用已有清单、正文包及未变更的加密历史。每轮最多上传 4 个 PDF 和 256 个其他对象。D1 安装参数超过 950,000 字节时拒绝换版。
3. 经入口提交馆内修改时，登记正在写入的请求数和修订号。普通读者新增记录与纯书目、出版草稿提交标记 `refreshing`，其他修改或结果不明标记 `stale`。备份不完整、暂停、过期或仍有在途写入时不自动接管。写入返回超时也不重放到另一端。仅在所有对象齐全、当地版本复查通过后，一条条件更新和 [D1 触发器](install.sql) 整体启用新目录与授权。已准备好后，源站探测失联才自动转入 `cloud`。
4. 在 `cloud` 期间，公网的受支持修改只写云端。Mac 恢复时，先核对本次开机报告、共享挂载、NAS、服务、Redis、内网、PDF、至少一条隧道和经原域名直达源站的就绪响应。[回传](../../../api/distribution/continuity.py)每轮最多 25 条，原 Django 校验权限、修订及内容冲突，再把变更和游标放在同一事务提交。两次健康观察需间隔 60 至 420 秒。只在最后序号、版本和写入状态仍匹配时交还。切回前再写一条会推迟交还，补收后重试。冲突或撤权导致无法导入时保留记录，等待核对。切回后云端会话失效，需重新登录。
5. 每日例行刷新、个人记录和未改变公开可见性的书目草稿更新期间，上一份有效完整副本继续待命。在途请求尚未结束时先暂停接管。完整副本缺少必需对象、可能改变公开可见性的变更，或入口已标记 `stale` 时，需要重新核对版本才能自动接管。内网直写、直接改库及后台任务没有经过公网的在途写入登记，可能在下次采集前尚未反映。Mac 完全离线时无法即时得知本机变更。受限阅读授权在快照生成 7 天后到期。长停机、真实云端并发和登录前恢复待核实。
6. 换版请求发出前，在本机保存待确认版本、文件摘要和保护清单。D1 已完成切回而 Mac 未收到响应时，下次运行只按 D1 匹配的版本补回执及解除已退休文件的保护。版本不符时不提前解除保护。保留上次已保存的导入游标，避免重复提交。

### 配置与停止条件

- 公网源站 API 可单独设置 `STL_CONTINUITY_BOOT_REPORT`，与任务的 `boot_report` 指向同一个本机开机报告。仅入口主动探测会携带 `X-STL-Storage-Probe: 1`，读取本次开机最近 420 秒内的挂载及 NAS 检查结果。挂载失败或报告无效时，专用探测返回 503。常规就绪接口保留原数据库和迁移检查，避免与开机任务形成循环依赖。未配置时单独 NAS 故障可能检测不到。NAS 探测有开机检查的间隔，最长可能滞后数分钟。
- 自动模式使用现有 `R2_STAGING_TASK_QUEUE`。Mac 的 `beat-lan` 读取公开调度白名单，`r2-staging` 工作进程读取 ingestion 角色配置，二者都要能读到同一个私有配置文件。该队列现有两个执行位置，同步任务用文件锁防止并发构建，避免长时间占用唯一的常规工作进程。旧只读回传仍使用原常规队列。

- 仅限全新隔离 D1，依次装入 [schema.sql](schema.sql) 和 [install.sql](install.sql)。初始 `continuity_state` 只有 `singleton=1` 一行，`mode=stale`、`valid_until=0`，`release` 必须匹配入口 `STL_RELEASE` 和目录服务 `RELEASE_ID`。入口的 `STL_STATE` 和两个内部服务的 `DB` 指向这一个 D1。入口 `PRIVATE`、目录 `EDITION` 和记录服务 `PRIVATE` / `READING` 都绑定同一个私有桶。只有原站入口对外。Web 服务使用 `STL_PUBLISHED_READS=1` 和内部绑定。旧演练库不能直接套用此结构。
- Beat 和 Worker 均配置 `STL_CONTINUITY_SYNC_FILE`，使用 Mac 当前用户独占的 0600 普通文件，包含 `writer=managed`、本机数据库名 `target`、`account_id`、`database_id`、限目标 D1 的读写 `token`、Base64 的 32 字节 `record_key`、`release`、准入账号 ID 数组 `actors`、`assets` 文件 ID 数组或 `published`、开机报告 `boot_report`、本目录 `tools`、Node 可执行文件 `node` 和 Web 构建目录 `web`。路径使用绝对路径。复用原 R2 客户端，保持 `STL_EDGE_PDF` 开启。旧的 `STL_CONTINUITY_PULL_FILE` 仅支持 `writer=cloudflare` 的只读回传，不能自动交还。
- 在 Mac 私有额度目录核对 `continuity-health.json` 的最近检查时间、状态和计数。持续 `origin-unhealthy` 先看开机报告和源站。持续 `origin-writing` 要先核实请求是否已结束。持续 `changed` 要核对来源修订和新到的云端操作。故障处理先保护 D1 日志、授权和 R2 对象。可将状态设为 `paused` 阻止新接管和业务写入，此时入口可能返回 503。云端尚有未回传记录时不得直接改路由、重置序号或删除对象。
- [身份验证](identity.mjs)支持通行密钥和本页开头说明的普通读者密码证明。在线绑定需启用入口 `STL_PASSKEY_ENROLLMENT`、Django `STL_PASSKEY_ENROLLMENT_KEY` 和内部服务 `ENROLLMENT_KEY`，使用独立随机 32 字节密钥，按小写十六进制配置。密码和 Django 签名密钥留在原服务。绑定凭证有效 120 秒，挑战仅一次。访问会话 20 分钟，普通续期上限 12 小时，保持登录时最长 30 天。
- [历史快照](../../../api/distribution/continuity_snapshot.py)绑定账号、账号版本、阅读文件、文档修订和 SHA。操作正文与历史使用独立的 `RECORD_KEY`。Worker 能解密。元数据、授权档案、工作台和页数据没有全部做应用层加密。正式迁移前需核对数据范围、真实用量、长期日志保留、故障恢复和回退。没有安装生产配置。

## 12 月 19 日基线（历史记录）

| 场景 | 已验证 | 尚缺 |
| --- | --- | --- |
| 当天故障 | [原共享恢复与开机任务](../../nas/README.md)已处理。19:22 再查本机和公网的就绪、首页、书库均为 200 | 未再次断电，登录前无人值守恢复仍需实测 |
| 公开内容 | 切断本地工作进程的外连，在本机 Cloudflare 模拟器以原网址读取原站构建。131 份 HTML 和 130 份站内导航响应通过检查。有 57 部作品、43 名学者、9 个主题、3 篇策划和 3 条阅读路径的详情，另含首页与目录等。收集 300 个图片地址，8 个浏览器样本未见破图，翻页和按题名查找通过 | 未逐项验收全部子栏目、筛选组合及图片。个人账号头像未镜像。公开演练中登录状态、登录页和受保护检索的预取、文章评论仍有 502，已单独记录 |
| 原阅读器 | 本地 Django 测试账号的有效会话访问合成双页 PDF。核对分段、选文、保存、刷新读回。撤权后文件返回 403。回传时保留原页、版本、文本选区和标签 | 未转移真实 PDF 与旧笔记。仅测新增笔记。未迁移进度、收藏、书签写入、删除、查字、独立下载权限和跨设备续登 |
| 原馆藏维护页 | 接收相同的编辑请求，保存书目简介，刷新读回。两个请求争写只有一个成功，冲突为 409。原 Django 收到三次修改，保留最后一份待审草稿，正式内容未改 | 只接受单一简介改动。未迁移其余栏目、锁、策划后台、助手、确认与发布，辅助请求未覆盖 |
| 积压写入 | 两条测试笔记、三次编辑共五条密文，从本地 D1 回传到隔离 Django 测试库。模拟第 3 条损坏，停在第 2 条。模拟本地数据变化时拒绝覆盖。恢复后补齐三条，再拉零条。单条回滚、重复投递、错误归属、权限撤销和换状态均检查 | D1 的远端查询由测试传输层模拟。没有配置生产拉取凭据、无人值守任务或生产数据库写入。原站链路未连续停机 72 小时 |

## 运行方式与边界

- [collect.py](collect.py) 使用无 Cookie 的本机公开接口。只取列明的 API 和媒体，去除策展人个人头像引用。按作品字段排序并检查唯一性。[exercise.cjs](exercise.cjs) 用同一份 vinext 构建预渲染原页面和 RSC，浏览器请求由 Playwright 拦截，不改 DNS。第三个参数可选，输出 752 个逻辑对象的私有清单和按摘要命名的文件。约 52 MiB，另需同一构建的客户端依赖。清单最后生成，不能把此目录直接映射为公开站点。
- [catalog.mjs](catalog.mjs) 是内部读取服务。公开请求先查源站，数据库就绪接口失效时避免把仅剩框架的 200 当作成功。正常返回、拒绝、下架、重定向与限流不替换。只有白名单页面和图片能走备用读取。按原 URL 提供预生成结果，书目动态筛选时交还原组件。简查只覆盖书名、原名、副标题、贡献者和部分 ISBN，与正式全文和观点检索不同。原站未配置新绑定，既有分发策略不变。
- [records.mjs](records.mjs) 处理原阅读和编辑接口。历史演练的短会话摘要只用于无正式状态行的独立验证，自动同步测试使用新授权表。历史演练的 100 条新增批注限制只适用于没有正式状态行的旧脚本。真实个人资料未迁移。
- 原回传脚本已移至 [Django](../../../api/distribution/continuity.py)。按序核对账号、版本、文件摘要和权限，调用原批注序列化器和工作台草稿服务。记录和游标在同一事务内保存，失败时停留在上一次成功位置。
- OCR、原件归档、观点与语义检索、本地推理、知识索引及依赖馆内证据的助手仍需本地服务。天翼云盘没有接入。未开通付费服务。Cloudflare [免费额度](https://developers.cloudflare.com/workers/platform/limits/)的 CPU 预算仍需在实际账户上量测。内部 Worker 可使用[服务绑定](https://developers.cloudflare.com/workers/runtime-apis/bindings/service-bindings/)，无需开放另一个公网地址。

## 隔离复核命令

从仓库根目录运行，WEB 指向同一源码构建出的隔离 Web 目录，含 node_modules、dist/client、dist/server。使用 Node 26、项目依赖、Edge 和项目 Python 环境。正式数据库的环境变量不得传入隔离测试。公开收集需要本机源站，后续测试不接公网书库。

```sh
export APP="$PWD/deploy/cloudflare/continuity"
export WRANGLER_SEND_METRICS=false
# 使用独立的依赖目录。此次复用了锁文件相同的本地安装。
mkdir -m 700 "$WORK/deps"
cp "$APP/package.json" "$APP/package-lock.json" "$WORK/deps/"
npm ci --prefix "$WORK/deps" --ignore-scripts --no-audit --no-fund
export NODE_PATH="$WORK/deps/node_modules"
(cd "$WEB" && NEXT_PUBLIC_API_URL=/api INTERNAL_API_URL=https://api.invalid/api INTERNAL_API_TOKEN='' ALLOW_DEMO_FALLBACK=false ./node_modules/.bin/vinext build)
(cd "$WEB" && node --import tsx --test tests/{runtime-api,admin-preview-v292,api-domain-boundaries-v305,work-reader-session-v406,public-source-session-20261115,admin-session-v305,auth-session,subdiscipline-reader-session,work-reader-session-refresh}.test.mjs)
node --test deploy/cloudflare/worker-tests.mjs "$APP/gateway.test.mjs"
node "$APP/package-check.cjs" "$WEB" "$WORK/empty-package-check"
# 本轮复用 19 日已核对的公开来源目录。仅需重采时运行下一行。
# "$PY" -B "$APP/collect.py" "$WORK/new-collection"
node "$APP/exercise.cjs" "$WEB" "$WORK/new-collection"
STL_EXERCISE_RECORDS=1 node "$APP/exercise.cjs" "$WEB" "$WORK/new-collection" "$WORK/new-objects"
cd api
function continuity_pytest() {
env -i PATH="$PATH" HOME="$HOME" WEB="$WEB" NODE_PATH="$NODE_PATH" PYTHONDONTWRITEBYTECODE=1 \
  DATABASE_URL='sqlite:///:memory:' CACHE_URL='' CELERY_BROKER_URL='memory://' \
  CELERY_RESULT_BACKEND='cache+memory://' DJANGO_SETTINGS_MODULE=config.settings \
  PYTHONPATH="$APP:$PWD" "$PY" -B -m pytest -p no:cacheprovider --nomigrations -q "$@"
}
continuity_pytest "$APP/test_recovery.py"
continuity_pytest tests/test_accounts.py tests/test_stl4_launch_registration_20261107.py
continuity_pytest tests/test_stl_edge_free.py -k "selection or pdfs_fit or edge_same or pinned_auto or hot_rotation or inventory_checks or legacy_heat or transport_reuse"
```

12 月 20 日前一轮复核退出码均为 0。构建、隔离 Web 的 5 个文件及依赖类型检查、前端 49 项、Worker 16 项、Django 账号 17 项、原文件分发 8 项、隔离联调 1 项、调度配置加载、两组页面演练和四份 Wrangler dry-run 通过。该轮使用 Node 26、Edge、Miniflare 和内存 SQLite。

### 12 月 20 日追加联调

沿用上面的隔离目录，另启空白 PostgreSQL 18，仅监听临时私有 Unix 套接字，拒绝 TCP。下列 `PGHOST`、`PGPORT`、`DATABASE_URL` 仅指这次空实例。测试完成即关停。

```sh
cd "$PROJ"
STL_RENDER_ONLY=1 node "$APP/exercise.cjs" "$WEB" "$WORK/validated" "$WORK/day3/render-$RUN"
node --test deploy/cloudflare/worker-tests.mjs "$APP/gateway.test.mjs"
node "$APP/package-check.cjs" "$WEB" "$WORK/day3/pack-$RUN"
STL_EXERCISE_RECORDS=1 node "$APP/exercise.cjs" "$WEB" "$WORK/validated"
cd api
env -i PATH="$PATH" HOME="$HOME" WEB="$WEB" NODE_PATH="$NODE_PATH" TMPDIR=/tmp/ PYTHONDONTWRITEBYTECODE=1 \
  PGHOST="$PGHOST" PGPORT="$PGPORT" DATABASE_URL="$DATABASE_URL" CACHE_URL='' CELERY_BROKER_URL='memory://' \
  CELERY_RESULT_BACKEND='cache+memory://' DJANGO_SETTINGS_MODULE=config.settings PYTHONPATH="$APP:$PWD" \
  STL_TEST_CATALOG="$WORK/day3/render-$RUN" "$PY" -B -m pytest -p no:cacheprovider --disable-warnings \
  --tb=short --nomigrations "$APP/test_sync.py" "$APP/test_recovery.py" tests/test_r2_staging_upload.py \
  tests/test_asset_content_access_v301.py tests/test_stl_edge_free.py
```

最后一轮退出码均为 0。PostgreSQL 及模拟器 53 项，Worker 17 项，四份只编译包检查通过。入口、目录、记录、Web 压缩体积分别为 3.38、1.10、95.55、2,338.44 KiB。复用 490 项匿名来源，752 个逻辑对象分三批装入本地 R2 后用 D1 整体启用，261 份页面及导航逐项校验摘要一致。浏览器另抽查 8 页和翻页检索，0 破图。本次 28 次预期之外的接口响应归于匿名登录与续期 401、探索预取 503、文章评论 404。依赖有弃用警告。

合成场景验证两轮断源、上传中转边界与并发预约、热门归还、保护清单缺失、旧文件清理、每轮只写一份对象、缓存丢失、同步中撤权、写入竞态和切回后不重复显示笔记。自动同步测试用临时会话，通行密钥另由虚拟验证器测试。D1 查询和 R2 写入通过本地适配器送到 Miniflare，没有使用正式网络写接口。Mac 现有开机报告和公网就绪响应另经只读核对通过。未断开真实设备、启用正式任务或切换服务。

### 重启和回执丢失复核

12 月 20 日追加验证。上述 PostgreSQL 命令末尾加 `tests/test_readiness.py tests/test_functional_readiness_v305.py` 后通过 65 项。正式站的 D1 请求封装此前未在受管流程中经过测试，修正了 SQL 参数传递方式。新增测试从私有配置启动真实任务，经过 HTTP 序列化和模拟传输送至本地 D1。模拟 NAS 独立故障、恢复中再失联、仅日期变化的重建失败、云端完成切回后丢失响应，以及随后重复断源。再次验证 261 份页面与导航，8 页抽查未见破图。匿名身份、续期、探索预取和评论请求仍有限制。完整工作树 Worker 测试 17 项，隔离检查点仅含本任务及其原有依赖，Worker 测试 13 项，另外 4 项为工作树其他开发。入口 dry-run 压缩体积更新为 3.41 KiB。

运行 `sh -n "$APP/queue-check.sh" && sh "$APP/queue-check.sh"`。要求 PATH 可用 redis-server 以及已设置项目 Python 的 PY。隔离 Redis 只有临时 Unix 套接字，关闭 Celery 立即执行模式。由实际 Beat 调度组件先投递一条，再启动独立工作进程消费，退出后重复一次。两次均识别模拟 D1 的暂停状态并落下本机回执，退出码 0。未在真实 Redis 登记定时任务，未操作正式机启动项。此项验证队列与进程重启，不覆盖整机断电。

## 已撤下的试点

早期曾用独立页面验证两份合成材料，另生成过简化目录，均已从工作树移出。错误的产品方向已停止。试点 Worker 关闭 workers.dev 和预览入口，替换为空响应。临时 Mac 登录项已撤销。试点 D1 和私有 R2 仍保留合成记录，旧版本无意中包含试点访问文本与公开素材，两份试点凭证已轮换、停用并到期，核对可用数为零。专用 Wrangler 会话已退出。任何打包应从空的专用目录只复制所需文件，勿在含测试凭证、回执、登录配置或私有数据的目录执行无打包上传。正式站部署记录核对未变。
