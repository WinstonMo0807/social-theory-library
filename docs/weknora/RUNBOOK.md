# 运行、维护和恢复

## 本机入口

工作树为 source/stl-weknora，候选包放在本人专用的 ~/.local/share/stl/weknora-standard 下。已安装的 1.5 和生产运行目录没有替换。候选 1.6 的“工作台 → WeKnora 技术管理”打开独立窗口。需要书库系统状态和检索运行管理权限。先看状态，需要时再启动。解析器启动和退出较慢，等待自动刷新或点“刷新”。单项仍未就绪时检查本机日志和对应端口，不能按所有服务正常处理。macOS 内存压力为 4 时禁止启动。关闭窗口不等于停止后台服务，试验完使用“停止…”并检查全部已停止。

Vue 只通过 127.0.0.1:59446 进入。内嵌 WKWebView 使用临时网站数据存储，独立登录，不接管账号密码，不实现 SSO。点“重新载入管理页”会重建临时会话。上游页面的正常操作沿用它自己的权限。试验账号只属于本机隔离租户，未增加 STL 用户或更改权限。授权管理员在本机私有目录保管 admin.json，严禁复制到代码、工单、模型上下文或网页地址。不要使用正式站点密码。管理窗口的身份门槛不能替代上游认证，也不能限制其他能连接本机端口的程序。禁止穿透、共享到局域网或映射到站点。WK 导航只准本机源，用户明确点选、严格匹配的现有 reader 链接交给系统浏览器并独立验权。此导航限制不等于资源请求防火墙。

原生入口的“原文文档”和“考证草稿”来自本地 kb.json 与 wiki.json，仅跳转到对应知识库详情。没有生成模型时首页可能引导补配置，可用详情直达。核页草稿在独立库的 Wiki 内。馆员若发现错字，应在 STL 原流程修订。这里的技术库只能重建副本，不得把技术管理员的修改回灌为馆方原文。禁止把手动库开放给读者或共享客户端。

|功能|v0.9.1 原生位置及 API 线索|实际覆盖|
|---|---|---|
|登录、列表、文档|frontend/src/router/index.ts，Login.vue、KnowledgeBaseList.vue、KnowledgeBase.vue，/platform/knowledge-bases 与 /:kbId，routes_knowledge.go|Edge 和 WK 容器实开列表和详情|
|分块、导入和调试|KBChunkingSettings.vue、KBChunkingDebug.vue，POST /api/v1/knowledge-bases/:id/knowledge/manual，GET /api/v1/chunks/:id|文档界面看到分块入口，API 实写、核对，未遍历全部调试操作|
|模型、向量和检索设置|ModelSettings.vue、KBModelConfig.vue、VectorStoreSettings.vue、RetrievalSettings.vue，routes_infra.go 的 models、vector-stores|API 配置本机模型、Qdrant 检索实测，表单未遍历|
|检索测试和评估|routes_knowledge.go 的 hybrid-search，routes_chat.go 的 knowledge-search，routes_infra.go 的 evaluation GET/POST|前两者跑过。未确认独立评估可视化页面，未运行上游生成评估|
|Wiki|WikiBrowser.vue、WikiRevisionDrawer.vue，routes_knowledge.go 的 /knowledgebase/:kb_id/wiki，frontend/src/api/wiki|API 草稿、冲突及历史实测。编辑、目录和异步恢复未逐一实操|
|Agent、Memory|AgentList.vue、AgentEditorModal.vue、MemorySettings.vue，routes_agent.go、routes_memory.go|核过源码和路由，未授权后台执行|
|系统队列与任务|/platform/system/queues 重定向到 settings 的 runtime-queues，routes_auth_tenant.go|未执行破坏性队列操作，未核全部失败重试交互|

## 版本和配置

- 独立工作树 WeKnora-v0.9.1 及 WeKnora-main 保持干净。构建和测试仅针对 [v0.9.1](https://github.com/Tencent/WeKnora/releases/tag/v0.9.1)。Vue 复用此前本机构建的同版 dist，逐目录对照 src 无差异，没有重新做依赖可复现性验证。升级需从新版本锁文件重建并独立验收。保留源码许可证、Go、前端与 DocReader 的许可文件。
- 本次 Go 使用原始 cmd/server、CGO、单并行度、480 MiB 软限制和独立 modfile。无 Lite 标签或 Lite overlay。复用已缓存并带 Darwin 空值、类型及长度保护的 go-m1cpu v0.1.6，未改上游工作树。原构建日志在 $LAB/build.log，原命令在 $LAB/build.sh。仓内 [build_mac.sh](../../deploy/weknora/build_mac.sh) 把这两行保护重放到独立副本，要求绝对 WK、全新 STAGE 和已备妥的本机模块缓存。只做脚本语法检查，完整重构建未复跑。
- $LAB 是 ~/.local/share/stl/weknora-standard，0700，umask 077。服务依赖同机 native-lan-20261122 的 Redis、nginx、Python 及现有 58911 本机推理。独立的 pgsql/ 为 PostgreSQL 18.7 副本，另准备同版 pg_trgm 和 uuid-ossp。qdrant 是 v1.16.2 Apple ARM 二进制，发布归档 SHA256 为 d409dbfb018aeab4ca056c45456303bd8d87cc136aeabe9b612f2e80f29319ab。DocReader 使用上游 docreader 目录和锁文件，Python 3.12，uv sync --frozen --no-dev。仅在私有副本将两处 gRPC [::] 监听改成 127.0.0.1。
- [prepare.py](../../deploy/weknora/prepare.py) 接受上游目录、Vue dist 和结巴字典绝对路径。它为这台 Mac 的固定试验路径生成配置及七个 plist，非通用安装器。先备份并停服，禁止在运行时更换参数。数据库若已存在而密钥缺失则停止。仅初始空环境允许人工单次初始化试验管理员，之后禁注册。本次已关注册，勿重新打开。private.json、admin.json、models.json、数据文件、向量及认证回执均不得入库。
- 独立端口依次为 PostgreSQL 59441、Redis 59442、Qdrant 59443/59444、Go 59445、Vue 本地代理 59446、模型桥 59447、DocReader 59448。launchctl bootstrap 和 bootout 只针对本机 gui 域的 com.winston.stl.weknora.*，未安装开机自启。Go 和 DocReader 使用本机 sandbox-exec 配置，升级系统后重测回环限制和文档兼容性。运行台采集 launchctl、ps 及服务连通性。API 另查 health、Vue 查根节点，其他端口 TCP 可连不代表任务和模型可用。
- 模型桥以独立密钥鉴权，连接 58911，本机 stl-e5（384 维）、stl-rerank 共用已有运行时。导入采用 passage，原始检索由 Django 提供 query 向量。未新增云端推理场景。usage.jsonl 记类型、计时、输入项数和可用词元；界面只读最近 2 MB。operations.jsonl 轮转约 4 MB，记录操作和快照，运行日志另在 logs/。不应把管理员调试日志上传。业务受控密钥与试验租户密钥隔离。
- 试验 KB 采用 Document，chunk_size 1024、overlap 0，关键词及向量开启，Wiki 与图谱关闭。手动导入的 publish 仅在不共享的隔离 KB 内使块可检索。独立 Wiki 库不指向整馆。绑定代次或模型变化要新建隔离投影，禁止原地复用旧回执。当前回执不证明未来上游模型配置未被改动，未通过实际模型身份与权限核验前严禁设置生产候选开关。

## 复核和恢复

1. 使用本机专用 Python 3.12。置 ST 为隔离 STL 根目录，NAT 为原生运行目录，LAB 如上。仅在本机授权维护会话运行，禁止打印环境、令牌和书摘。$LAB/readonly.py 通过 service.webenv 获取连接，再强制只读事务并核实。scope 和出版变化时应重新抽样。$LAB/whole.py 为分批预检，$LAB/sources.py 从 chosen.json 取样。原始样本文件与向量只留在私有目录。
2. 只在隔离服务正常、独立租户及资源可用时，用 $LAB/ingest.py 核对既有 12 份回执。代码调用 weknora_import.ingest，不会自行扩大全馆。未决记录先读原生目录和分块，核对无误才继续。碰到版本、权限、文本、哈希或重名冲突马上停。没有证据证明未落库时不能清空 pending 或盲重试。
3. $LAB/sample_scope.py 测排他范围，$LAB/bench.py 调用仓内 compare_standard.py。保存结果前先封存既有日志，缓存仅在文档顺序、身份、修订和模型一致时复用。$LAB/wiki_run.py 有写入，不应作为只读复核命令。另可用 evals/weknora/sample_mac.py 4 采集四次数据，输出定向到受保护文件。检索统计和资源结果见 [RESULTS](RESULTS.md)。
4. 当前回退只需保持 Django 候选配置为空、关闭运行台试验服务并核七个作业及监听都已消失。现网代次、Meili、worker、安装包、用户身份与读者数据均未更改。旧索引不可删除。遇到不可验证来源、越权、撤回未传播、压力临界或虚假成功，一律停止试验，保存脱敏故障记录。
5. 将来若切换，先冻结导入，保存原件、正文修订、旧代次、数据库一致备份和 Meili 快照。Standard 在停写后另备 PostgreSQL、Redis、Qdrant 快照、文件、回执和匹配版本的配置，凭据经独立加密托管。异机或新端口恢复到独立目录，核对校验值、关系计数、锚点、访问矩阵、任务重试及旧批注。恢复未验证前不进入灰度。灰度只按完整已核版本开，旧代保持可用，失败立即撤掉候选开关并恢复原进程版本，重新核对现行资格及未决任务。不得用旧备份覆盖读者新增研究。
6. 升级先记录上游 SHA 和数据库迁移号，在独立副本正向迁移。对比路由、手动导入、enable、offset、knowledge_ids、query_embedding、模型身份、Wiki 版本、前端路由及权限，重放两处 DocReader 和两行 CPU 适配，覆盖回归、真实范围及资源对照。失败恢复原副本和匹配二进制，不对生产做未验证的降级迁移。权限调整、上线、旧数据删除及替换已安装应用另行审批。

本机构建候选位于 `~/.local/share/stl/weknora-standard/candidate/书库运行台-1.6候选.app`。已安装的 /Applications/书库运行台.app 保持 1.5。仅打开候选窗口不会启动 Standard。测试包和正式包使用同一运行台配置体系，不建议同时运行。应用打包前需保留固定版本所需的 Git 对象，运行 apps/stl-operations-macos/build.py 时显式指定独立目标，禁止指向已安装应用。候选运行台测试命令见 apps/stl-operations-macos/tests/weknora_control_test.py 和 weknora_bridge.py，后者只接受隔离的 QA 模板副本。
