# STL Intelligent 的本次任务与论文核对

2026 年 12 月 20 日，已同步本地工作区。17 个源码与测试文件以本轮开始时的工作区快照为基线，含 4 个新文件。未提交、推送或部署。沿用现有浮窗、编辑器和私有任务表，没有新增页面、依赖或迁移。原站仍使用旧问答协议和额度规则。

## 管理员实际怎样使用

1. 在当前条目提问。例如“历史制度主义如何解释制度变迁？请比较结构约束和行动者的作用。”
2. 打开“本次任务”核对当前页面、编辑栏位、所选项数和近期操作。可以写一句目标，或从“查看已保存的任务”带入自己的进度。确认过的项数、待商榷项数与待处理项数分开显示。管理员主动带入任务名后仍可编辑。
3. 如果只想依据论文回答，选择“查学术论文”，核对检索词和资料库。系统只把公开检索词发给所选库。可勾选两到三篇，默认不加入本馆内容。需要比较时勾选“同时对照本馆资料”。也可以在问题里写明“只用 Crossref 论文”，本次就限定该库，不能混入馆藏。
4. 打开“请 GLM 完整回答”核对即将发送的问题、目标和带编号的材料，再确认发送。检索、换论文、修改目标、复核选段都不会调用模型。普通问题仍可用原有快捷核对。
5. 先看回答，需要查证时再展开“判断依据与检索过程”“引用与材料”和“GLM 原始回复”。按编号对照论文题名、第一作者、期刊、年份、DOI、开放许可和实际发出的摘要文字。管理员选段、删改、复核后填入空栏，仍需在编辑器中保存。原稿有值时不覆盖。
6. 问“出处呢？”或“原文呢？”时，按原题和当前追问重新取材。切换书目版本或对调对象次序后不复用原问题。摘要中没有的页码必须查原文。要另起任务，可直接输入独立的新问题。

## 上下文和检索边界

- `intelligent_long_answer.py` 和 `intelligent_assignment.py` 复用现有问答接口。按管理员、登录版本、对象类型、ID、版本和顺序限制原问题的使用。只复用已确认的问题、任务选项和检索范围，不把上轮的模型答案当证据。原问题与当前追问合计最多 240 字，超出时请管理员概括。手动目标最多 120 字。
- 当前页所见栏位名、是否未保存、勾选数、最近四类操作与所选任务的数量统计帮助理解意图。近期操作来自同一管理员在当前标签页的助手事件，保留 90 分钟，不能据此断定管理员已保存或已认可。浏览器保留对象引用、事件标签和临时句柄。任务历史记录仍在本机。未保存的字段正文、私人任务名与批注不会随任务进度自动发送。
- `intelligent_scholarship.py` 只在资料库已启用、命中主机白名单且权限符合时读取 [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) 或 [OpenAlex](https://developers.openalex.org/how-to-use-the-api/rate-limits-and-authentication)。每次分别最多请求 24 或 16 条。按题名匹配、期刊、作者、年份、DOI、ISSN、开放许可、摘要完整性和可见撤回标记筛选，过滤明显命令文本。相同 DOI 的题名冲突时两者均弃用。按期刊、第一作者、题名、摘要及 DOI 去重，最多列出五篇。不保证同行评议、观点独立、撤稿信息完整或检索穷尽。
- 返回不足两篇时不生成论文比较。限定只查知网、万方、维普或谷歌学术时提示手查，不代换为其他库。没有付费库登录、批量下载或网页抓取。中文题名和跨语种覆盖有限。开放摘要片段只能支持片段中能核对的内容。
- 资料库请求每分钟按管理员 12 次和站内 50 次限流，同一检索优先复用结果，收到 429 后该库暂停一小时。检索快照、问答与追问缓存有效期各 30 分钟。缓存由 Django 的缓存后端提供，实际部署需要复核多进程共享。检索票据绑定当次任务和来源。换目标、版本、来源、任务进度或权限时重新核对，不能把浏览器提交的摘要当成来源。
- 本机组织检索并编号，Worker 按签名校验请求，只接收限定字段。模型收到的是研究问题、任务提示和所选证据。角色、操作和进度均不计入引文。页面提供供人核对的简短依据与完整可见回复，不获取或展示私有思维过程。程序单独检查引用编号、摘要逐字匹配、缺少依据的段落、部分常见过度归因和未知页码。提醒不能代替学术评审。

## 免费额度和验证权限

[Workers AI 公开价格](https://developers.cloudflare.com/workers-ai/platform/pricing/)列明每天 10,000 Neurons，北京时间 08:00 重置。使用同一个 `@cf/zai-org/glm-4.7-flash`。在本地候选中，完整问答和真实验证共用同一账本与每日 9,500 Neurons 的停止线。此前测试受每位管理员 40 次、站内 160 次和 7,000 Neurons 的限制。本轮取消交互验证的固定次数限制，保留后台批次原限制。先预留，回执可靠时按计量值和本机折算值中的较高值结算。回执不全保留预留，模型限流或计量异常时停用。额度不足仍可手动编辑和查资料。

| 场景 | 签名请求上限 | 输入预算 | 输出上限 | 单次预留 |
| --- | ---: | ---: | ---: | ---: |
| 普通完整回答 | 2,400 字节 | 6,144 tokens | 1,280 tokens | 80.384 Neurons |
| 论文对照 | 4,800 字节 | 8,192 tokens | 2,048 tokens | 119.6032 Neurons |

Wrangler 经用户授权保留 [OAuth 钥匙串登录](https://developers.cloudflare.com/workers/wrangler/commands/general/)，权限限账号读取和 AI 调用。不在仓库保留凭据。授权可被撤销，也可能需要重新登录。当前权限不能核实账户套餐、账单和所有项目的消耗，暂留 500 Neurons 余量。STL 账本仅能约束经过它的请求，不能保证同一账户下其他程序没有用量。未开通付费功能或修改账单设置。

## 验证结果和限制

- Crossref 实查 historical institutionalism，在 24 条中初筛 9 条，去重后列出 5 条，选 2 条。OpenAlex 匿名访问返回 429，成功解析和冷却仅有离线样本覆盖。
- 真实 GLM 验证采用固定管理员、候选 Worker 构造的请求和授权后的 Cloudflare 接口。两次均正常结束，共 1,529 输入、1,091 输出，回执合计约 48.12 Neurons。第一次只有短摘要。在已发片段中找不到“路径依赖”“关键节点”等表述。第二次增加开放摘要、改提示并加入合成条目，7 处带编号的短引文中 5 处逐字相符，2 处不符，正文及本馆对照缺编号。几处条件同时改变，无法单独归因于模型、提示词或材料。逐字相符率不能换算成学术准确率。
- 本地 Edge 回放使用隔离 PostgreSQL、测试管理员和读者、真实公开检索结果和第二次真实 GLM 可见回复。发送前逐项比对输入，原答逐字复核，覆盖来源切换、选择论文、加入本馆、三项默认折叠、选段填入及撤销、追问和改目标、390 像素宽度、读者不可见。没有在公网执行新协议，没有复测全部 77 个管理入口，没有运行大规模 OCR。
- 自动化命令见下。均在隔离副本运行，最终退出码均为 0。后端 302 项通过，跳过 1 个 OCR 边界用例，203 条警告。网页 427 项、Worker 10 项通过。前端构建及资源预算、类型、ESLint、Django 配置及迁移检查通过。STC 中文审查 0 项必改、2 项提示，保留现有业务名称。构建仍有部分路由静态分类提示。

```sh
# api 目录，使用隔离的数据库、测试文件根目录和账本，未配置正式模型端点
python manage.py check
python manage.py makemigrations --check --dry-run
python -m pytest tests/test_intelligent*.py tests/test_stl_edge_free.py tests/test_publication_idle_recovery.py tests/test_workspace_edits_v306.py tests/test_stl4_manual*.py tests/test_stl4_field_assistant_commands_20261024.py tests/test_field_assistant_refresh_v306.py tests/test_v307_shared_curation.py tests/test_scholar_draft_evidence_20261109.py tests/test_curation_registered_sources_20261110.py -k 'not test_ocr_boundary_cases' --disable-warnings --tb=short --reuse-db
# web 目录
node scripts/run-unit-tests.mjs
node node_modules/typescript/bin/tsc --noEmit --pretty false
node node_modules/eslint/bin/eslint.js components/admin/workflow/{intelligent-desk.tsx,intelligent-questions.ts,intelligent-response.tsx,intelligent-answer.tsx,intelligent-study.tsx}
npm run build
# deploy/cloudflare 目录
node --test worker-tests.mjs
# 仓库根目录
STC_UPDATE_CHECK=0 stc check --profile for-web-dev web/components/admin/workflow/intelligent-{study,response,answer,desk}.tsx web/components/admin/workflow/intelligent-questions.ts
```

本机交付目录为工作区下的 `audit/STL_Intelligent_学术来源_20261220/`，含原答、来源对照、截图、回放摘要、工作区增量和源码摘要校验。回放不会重新扣除模型额度。上线前须另外验证 Worker、Django 和网页之间的正式兼容性与账号用量，部署需单独授权。
