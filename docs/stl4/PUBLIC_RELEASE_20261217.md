# STL 公网改动与 Git 对照 · 2026 年 12 月 18 日

核对对象是 [正式书库](https://books.winstonmo.com/) 截至 12 月 17 日晚的发布版本。12 月 18 日只做检查和 Git 归档，未重新发布。下文的提交号均可在仓库主线查到。

| 归档范围 | Git 记录 |
| --- | --- |
| 公网应用源码、Cloudflare Worker、配套测试与说明 | [dcface46](https://github.com/WinstonMo0807/social-theory-library/commit/dcface46f82dc8265d4ebd491caa199e2630f4e4) |
| 正式机调度、开机检查、存储保护模板与测试 | [957762fc](https://github.com/WinstonMo0807/social-theory-library/commit/957762fc209cf99249b9760e6fc03f327779b8a1) |
| 相对原主线的 114 个文件 | [从 a165ba8d 到 957762fc 的差异](https://github.com/WinstonMo0807/social-theory-library/compare/a165ba8dc589b8954a1ffb490115942c6445fe22...957762fc209cf99249b9760e6fc03f327779b8a1) |

## 公网发生了哪些变化

| 业务 | 已上线的变化 | 对应实现 |
| --- | --- | --- |
| 发布与索引 | 已被生效新版替代的旧发布事件停止重复投递，完成回执保留。仅租约或重试状态变化时跳过无效索引唤醒，保留内容变更、撤回及五分钟兜底检查。 | [发布处理](../../api/catalog/services/knowledge_publication.py) · [索引唤醒](../../api/catalog/discovery_signals.py) · [恢复](../../api/catalog/services/projection_refresh.py) |
| PDF 上传 | 浏览器继续直传私有 R2，按缺片批量签名，每批最多 12 片。有空位即续传，确认失败后复用已收分片。服务端并行盘点、复用连接，并在锁内核算预留。NAS 入库和书库中转保留。 | [上传器](../../web/lib/r2-multipart-upload.ts) · [收件服务](../../api/ingestion/services/r2_staging.py) |
| 阅读与下载 | 仍由书库校验权限。大陆和地区不明的请求沿用源站，其他地区可读取符合条件的私有热门副本。支持分段读取，缺失或校验不符时回源。按最近 14 天热度和文件大小选择副本，复用已校验的 OCR 或书签版本。 | [选择副本](../../api/distribution/edge.py) · [授权](../../api/distribution/views.py) · [分发 Worker](../../deploy/cloudflare/library.mjs) |
| 后台资源 | 定向分发带版本指纹的后台资源，保留读者端原有静态资源路径。 | [路由与绑定](../../deploy/cloudflare/prepare.py) · [静态资源筛选](../../deploy/cloudflare/static.py) |
| STL Intelligent | 保留原管理页浮窗，按栏目、当前对象和可用字段做编目、人物辨识、选材及发布前检查。可查开放书目和人物资料。书目等修改由管理员核对，原发布流程不变。 | [浮窗](../../web/components/admin/workflow/curation-sidebar.tsx) · [只读工具选择](../../api/catalog/services/intelligent_harness.py) · [来源核对](../../api/catalog/services/intelligent_sources.py) |
| 成稿与对读 | 特别策划可核对正文短引并附出处。阅读路径可指定两部作品，再补充对读问题。匹配到书名不代表已有充分的学术依据，仍须核对原文和版本。 | [短引核验](../../api/catalog/services/intelligent_citations.py) · [对读](../../api/catalog/services/intelligent_guide.py) · [编辑器](../../web/components/admin/workflow/citation-assistant.tsx) |
| 学者展示 | 首页和学者页使用完整展示的 4∶5 肖像框。首页通用规则在后加载的样式中生效。12 月 15 日补齐 5 人、重绘 16 人，另 22 人沿用原图。 | [首页](../../web/components/public/home-curated-section.module.css) · [通用样式](../../web/styles/components/library-chrome.css) · [学者页](../../web/components/public/scholar.module.css) |
| 正式机 | 已启用系统启动、NAS 挂载互斥与来源检查。目录访问、PDF 分段、书内检索分别检查。公网调度允许助手队列每分钟检查一次、热门副本每半小时轮换一次。 | [调度名单](../../deploy/macos/public_scheduler_settings.py) · [调度周期](../../api/config/settings.py) · [启动恢复与模板](../../deploy/macos/BOOT_RECOVERY.md) |

## 哪些变化已在原主线

- `f55524ce`、`4cea7082` 和 `c73ae94c` 已记录[管理台、跨页上传和回收](ADMIN_WORKSPACE_20261201.md)。`8b41b194` 已记录[公网隧道](../../deploy/network/MAC_REGIONAL_TUNNEL.md)。
- `f303b2da` 已记录[公网直传、断点恢复与按需读页](PUBLIC_PDF_TRANSFER_20261211.md)。`54f9a17b` 已记录[两个独立的 R2 入库处理位](EXTERNAL_PDF_TRANSFER_20261212.md)。
- `afdf6e16` 和 `70a31f9b` 已记录[小页 OCR、阅读限流、索引状态及提取丢页保护](READER_REPAIR_20261213.md)。本轮未重新执行 OCR。

## 配置、费用与数据边界

- [R2 预算](../../api/distribution/edge_budget.py)将上传和阅读分别限制在 1.98 GB 和 7.95 GB，按十进制计算。按上线记录，`staging/` 下的上传对象 3 天过期，未完成分片 1 天中止。`reading-v1/` 的阅读副本由书库轮换。桶规则需在 Cloudflare 管理，Git 不会自动同步这些设置。应用的额度保护无法为整个账号保证零账单。
- [独立的助手 Worker](../../deploy/cloudflare/intelligent.mjs) 使用 GLM-4.7-Flash，签名校验后才能调用。[本机额度管理](../../api/distribution/intelligent_budget.py)按 UTC 日预扣和结算，模型预算上限为每天 8,000 Neurons，另有全站 160 次、每位管理员 40 次的每日上限。任一限制均可提前阻止调用，手工编目仍可用。
- Git 保存源码、配套测试、说明和脱敏模板。学者肖像、书目修订、读者与馆藏数据、PDF、真实挂载地址、授权文件、计费账本、运行日志和构建产物不随源码提交。单独检出代码不能还原整套正式环境。

## 核对结果与限制

12 月 18 日按正式发布清单反查。发布与索引、Cloudflare、助手浮窗、查证与对读四次发布涉及 6、10、20、3 个后端模块，去重后 34 个，与本次 Git 中的 API 业务文件逐项一致。正式目录的 938 个 API 文件与 5 个 MCP 文件也与主线一致。发布包的 3,308 个 Web 文件在正式目录中逐个匹配，旧版静态资源另行保留。

公网首页、健康接口、学者目录、浮窗脚本和首页样式均返回 200。两份静态资源与构建产物逐字节一致。43 位学者的肖像地址及媒体字段均与发布后清单一致。29 份系统启动配置和安装备份相符。Worker 离线测试 7 项、Mac 启动和存储离线测试 15 项通过。

两个 Worker 的配置以部署留档和本地生成结果核对，本轮没有登录云控制台复查当前路由、桶规则或账单。未重新验收大陆网络、无人登录时的 NAS 正文读取、完整权限流程或学术判断。独立 Pi 试验、新版页面上下文、任务历史、十项技能及新迁移均不在这次上线范围。
