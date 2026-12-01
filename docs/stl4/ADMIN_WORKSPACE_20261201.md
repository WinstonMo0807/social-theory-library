# 管理工作台与上传修复 · 2026 年 12 月 1 日

适用于本机候选版。线上账号清理已单独完成。

## 工作台清点

共核对 79 个文件路由和首页推荐位置视图，包括可继续使用的旧入口。下表按打开后的实际工作归组。权限以现有服务端与工作台权限为准。编目页沿用字段级材料、联网比对、候选与撤销。其余工作台的助手能在当前页面定位可用操作、待核对项和可填写的空栏。书目、学者、主题、理论和策划编辑器还可按材料用途整理摘录，附上管理员填写的出处，并在确认后填入空的文字栏。

| 工作 | 管理员要处理的问题 | 页面入口 |
|---|---|---|
| 编辑站点文字 | 逐项核对导航、文案和关联馆藏，比较预览与当前公开版本。 | `/admin/about`、`/admin/welcome` |
| 检查发布材料 | 逐项查看阻断原因、改动和读者预览，核对引用材料仍然公开。 | `/admin/about/preview`、`/admin/publication/[itemId]`、`/admin/publication/knowledge/[objectType]/[objectId]`、`/admin/publication` |
| 分析阅读与检索 | 比较最近三十天的热门馆藏、检索词和空结果，找出读者常搜而找不到的材料。 | `/admin/analytics` |
| 核对备份与恢复 | 比较最近成功备份、校验结果和恢复记录，确认涉及的数据范围。 | `/admin/backups` |
| 整理理论与学科 | 核对术语和别名，说明核心争论，以学者、作品和原页为观点提供依据。 | `/admin/candidates`、`/admin/disciplines`、`/admin/knowledge`、`/admin/processing/health/knowledge`、`/admin/subdisciplines`、`/admin/system-health/knowledge`、`/admin/theories/[nodeId]`、`/admin/theories/disciplines`、`/admin/theories`、`/admin/theories/subdisciplines`、`/admin/theory-nodes`、`/admin/theory-schools/[entityId]`、`/admin/theory-schools` |
| 整理书目 | 先核对原件和出版项，保留责任者角色，再检查缺项与发布依据。 | `/admin/cataloging/[sessionId]/candidates`、`/admin/cataloging/[sessionId]`、`/admin/cataloging/new`、`/admin/library/works/[workId]` |
| 编排栏目 | 选择位置、核对公开来源及排序，通过预览检查首屏和长标题。 | `/admin/content/[pageType]/[pageId]`、`/admin/content`、`/admin/recommendations?view=home` |
| 检查文件可用性 | 分别核对原件存储、公开副本和分发结果，定位出现错误的环节。 | `/admin/distribution`、`/admin/storage` |
| 确认文件归属 | 核对文件题名、责任者和 ISBN，选择已有版本或建立新版本。 | `/admin/intake/[itemId]`、`/admin/preview/evidence/[objectType]/[objectId]`、`/admin/preview/knowledge/[objectType]/[objectId]`、`/admin/preview/works/[editionId]`、`/admin/review/[itemId]` |
| 检查文字识别 | 打开质量异常的页，对照页面图像，再决定是否重做识别。 | `/admin/library/assets/[assetId]/ocr` |
| 校准目录 | 逐项核对章节标题和起始页，留意扉页、前言与正文的页码差。 | `/admin/library/assets/[assetId]/outline` |
| 核对原页 | 对照印刷页与 PDF 页，先定位首处偏移，再核对后续页码。 | `/admin/library/assets/[assetId]/page-mapping` |
| 查找馆藏版本 | 用题名或责任者缩小范围，比较版次与年份后打开需要维护的版本。 | `/admin/library` |
| 给当前版本配文件 | 核对书名和出版版本。已在收件台上传的文件可直接关联，随后查看阅读副本。 | `/admin/library/works/[workId]/files` |
| 核对配图 | 检查裁切焦点、图片来源、署名与使用许可，再查看实际展示比例。 | `/admin/media` |
| 安排今日工作 | 从待办进入具体对象，优先查看失败、需补材料或等待发布核对的记录。 | `/admin`、`/admin/review` |
| 辨认同名人物 | 比较原名、异名、年代和著作。保留能区分两人的证据，再决定归属。 | `/admin/people`、`/admin/scholars/people` |
| 诊断后台处理 | 区分排队、执行和失败，查看任务最近活动及失败阶段，核对是否可以续跑。 | `/admin/processing/health/candidates`、`/admin/processing/health`、`/admin/processing`、`/admin/processing/status`、`/admin/status`、`/admin/system-health/candidates`、`/admin/system-health` |
| 检查检索覆盖 | 对照当前修订、已处理数量和错误项，找到需要重新索引的材料。 | `/admin/processing/query-lexicon`、`/admin/processing/semantic-index`、`/admin/query-lexicon`、`/admin/semantic-index` |
| 检查服务配置 | 核对当前启用的服务、可用性与最近错误，再检查受影响的任务。 | `/admin/processing/settings`、`/admin/settings` |
| 编排阅读路径 | 确定读者的起点，给每一阶段配阅读材料，核对顺序和前置篇目。 | `/admin/reading-paths`、`/admin/theories/reading-paths` |
| 编写特别策划 | 从本期问题组织导语，逐段关联馆藏原页，再检查署名、期号、封面和展示日期。 | `/admin/recommendations/issues/[issueId]`、`/admin/recommendations/issues/[issueId]/preview`、`/admin/recommendations` |
| 核对回收记录 | 检查对象原属位置、删除时间和关联记录，再决定是否恢复。 | `/admin/recycle` |
| 策展学者页 | 以署名和馆藏作品核对人物身份，围绕研究问题梳理生平、观点和代表作。 | `/admin/scholars/[scholarId]`、`/admin/scholars` |
| 核对学术关系 | 确认关系两端、方向和时间，逐条回看支撑这段关系的原文。 | `/admin/scholars/[scholarId]/relations`、`/admin/theories/relations`、`/admin/theory-relations` |
| 搜索工作与资料 | 按书名、作者或任务编号查找，核对结果类型和关联版本，再进入对应的工作台。 | `/admin/search` |
| 处理管理员与读者反馈 | 从反馈定位页面和对象，核对复现步骤后更新处理记录。 | `/admin/support/feedback` |
| 审核并读校准 | 对照投稿所指的两个版本和段落，核对对应范围及修订，再查看公开审核状态。 | `/admin/support/parallel-calibrations` |
| 编写主题导读 | 用一个可回答的问题界定主题，选择不同角度的原文，检查与相邻主题的边界。 | `/admin/taxonomy`、`/admin/topics/[entityId]`、`/admin/topics` |
| 维护时间线 | 核对事件日期、时间精度和关联人物，连接可追溯的来源。 | `/admin/theories/timeline`、`/admin/theory-timeline` |
| 跟踪传输与收件 | 先看传输进度，再看后台识别。已有书目的文件可从该版本的文件页关联。 | `/admin/uploads` |
| 检查账号与角色 | 先核对账号身份、启用状态和角色，再打开对应的权限详情。 | `/admin/users` |
| 校订页面与批注 | 选择终稿页与实际工作台，对照同一位置后添加批注，核对标记是否跟随页面。 | `/admin/visual-review` |

## 文件传输与编目

管理员可以先建书目，也可以先传 PDF。在新建书目表单或已有草稿版本的文件页，按文件名选取本账号已收件或已开始传输的文件。选择记录绑定到批次和文件标识。收到原件并完成预检后，沿已有版本的补文件流程继续。已分别打开的收件和编目会话保留原记录，旧入口读取合并后的工作。已有正式原件、已公开版本和归属冲突会阻止关联。馆藏中同名的作品仍由管理员选择。

同一后台标签页内切换工作台时，已开始的传输继续。关闭或刷新标签页会中断浏览器读取本地文件。再次打开批次会显示预留文件名和已收到的字节，同一浏览器选择原文件可恢复。每个文件按服务端限额分片，本地路径默认 8 MiB，最多三个并发请求，末段在前序回执到齐后单独发送。已有传输沿用原分片大小。批次归属、会话、CSRF、服务端写入及哈希检查继续执行。

## 本机验证

固定管理员在 1440 和 390 像素宽度各检查 80 个入口。每个宽度均有 79 个入口出现一个助手，1 个馆长专属备份入口显示权限提示。160 次记录中页面宽度均未超出视口，无浏览器脚本错误。减少动效时，跳到主要内容的键盘入口在获得焦点后显示，避免覆盖左上方标志。详情页使用隔离数据库中的实际测试对象。该检查覆盖页面呈现和助手入口，未逐字段执行所有工作台业务。

在真实浏览器中选择 78.3 MiB PDF，上传期间切换到新建书目，选中传输中文件并保存，浏览器回到上传页后读得一条完整收件回执。记录 10 个请求，峰值三个同时在途。使用独立生成且内容唯一的有效 PDF 复测后，后台状态达到 ready，目标版本有一个原件、一个进行中的编目会话。实际队列查询返回一个版本任务和零个独立收件任务。另一轮使用已经存在的文件，系统保留了重复件核对提示。标题栏实测移动 140 像素，移动后仍可展开、收起。后端测试覆盖先上传、先建书目、双方已有会话、重复请求与读者拒绝。

同一候选源站、同一文件长度、同一接收接口，交错重放旧客户端和新客户端传输策略。旧策略每片另查两次会话。本机反向代理与数据库共用 Mac，公网带宽、Cloudflare 边缘节点及 NAS 的跨机时延未计入。

| 策略 | 分片数 | 第一次 | 第二次 |
|---|---:|---:|---:|
| 2 MiB，顺序 | 40 | 1.859 秒 | 1.773 秒 |
| 8 MiB，最多三个并发 | 10 | 0.505 秒 | 0.512 秒 |

## 首页与账号

首页自动策划位固定最近展示的一期，其余从已公开往期按日轮换，同一天刷新顺序稳定。后台编辑器可改期号和展示日期，已配置的首页推荐位继续优先。五个公开页面的 25 个视觉方案在工作区审计目录中独立供选。

正式库删除 26 个已确认的开发账号及 52 条测试设置、会话、消息和来源记录，27 条令牌记录解除账号关联。删除事务中曾从私有备份完整恢复 105 条记录，核对所有字段和外键约束，随后回滚恢复演练。6 个原有现用账号与两个固定测试账号均已保留。

后端针对性回归通过 71 项。前端针对上传、策展建议、进度计算的最终回归通过 16 项。Django 迁移一致性、OpenAPI 契约生成、TypeScript、前端生产构建及静态资源预算均已检查。逐入口观察与传输记录保存在工作区的 `audit/STL_管理端与上传核验_20261201.json`。
