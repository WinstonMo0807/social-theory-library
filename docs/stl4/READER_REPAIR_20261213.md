# 正文与检索修复　2026 年 12 月 13 日

## 变更范围

- Mac OCR 沿用本机 STL_OCR_SCRATCH 和已安装的 RapidOCR 模型。合并主线已有的小页渲染与每 16 个任务回收执行进程的代码。普通页保持原倍率下限。进程端口、挂载与原件不变。
- 已发布正文继续在独立草稿中处理。重识批次少于原非空白字符数的一半时整批事务回滚，任务指出页码，留待核对。缺页保留原文、段落及定位。人工改字受保护，核验页默认跳过，显式重新核验的旧记录保留。字数阈值只用于防丢字，未用它给内容打准确率分。
- 公网 Nginx 使用 deploy/macos/reader-rate-limits.patch。在原配置副本上执行 patch -p1，核对变更与 nginx -t 后再加载。保持真实来源地址、登录与找回、上传、MCP、鉴权及原压缩规则。每来源媒体 12 次/秒、会话状态 4 次/秒、检索创建和扩展 1 次/秒、轮询与上下文 6 次/秒，突发分别为 96、16、8、32。普通接口仍为 2 次/秒，突发 40。上述读者区限流返回 429。
- 观点和语义状态按当前公开版本、活动代次、来源指纹、阅读权限、正文校验、索引时间、错误、覆盖及片段计数判断。没有活动 Discovery 的旧环境保留原路径。无回执、版本变化或向量不足均不能冒充完成。此状态不授权阅读，也不保证实时检索质量。原全文投递与问答状态独立，缺新鲜检测时仍可为 unknown。
- 保留版本字段、历史记录及原服务启动配置。未写正式正文，未重建索引，未改发布权限或公开页面。已保留本机私有回退副本及数据库归档，经 pg_restore 全量读出检查。需要回退时恢复对应 API 模块、OCR 入口和 Nginx 配置副本，复核配置后重载 API 和入口，待队列空闲再重启识别及相关任务进程。

## 实测与限制

在隔离 SQLite 和本地缓存上执行下列命令，退出码均为 0。后端 223 项通过，另有 23 项子测试通过。OCR 17 项通过。

```bash
cd api
DATABASE_URL=sqlite:///$TMPDIR/isolated.sqlite3 CELERY_BROKER_URL=memory:// CELERY_RESULT_BACKEND=cache+memory:// python -m pytest --disable-warnings tests/test_{ocr_workspace_20261018,catalog_ocr_v306,reader_ocr_status_20261020,rapidocr_contract_20261027,catalog_availability_v306,today_work_processing_attention,discovery_projection_v308,discovery_status_20261109,selective_ocr_consumption_v302,admin_workflow_v280,publication_desk_20261022,reader_access_20261106,citation_reader_access_20261112,catalog_upload_selection,mac_upload_recovery,r2_staging_upload,stl4_upload_processing_scope_20261024}.py
cd ../ocr_service
python -B -m unittest discover -s tests
```

正式 OCR 和临时 OCR 对两份校验一致的 PDF 副本各识别 6 页，页码、尺寸及非空白字数一致。小幅扫描样本 6 页由旧运行模块的 0 字变为每页 772 至 868 字，另一份有一页仍为 0。未采用新识别结果。核对全库 26,896 行页面的正文、归一化文字、来源、定位、人工标记与修订指针，2 条人工修订及 58 个活动正文版本的分组摘要前后一致。

从正式数据库只读核查 58 个当前版本的观点和语义状态均就绪，旧字段 55 项等待、3 项失败未改。活动外部索引存在。没有执行逐片段语义验收。隔离 Nginx 对相同请求重放，旧配置首批 503，新配置 78 次媒体、16 次会话、20 次普通读取、首批与 20 次轮询全部通过，超额媒体和创建均为 429，其他区继续响应。

通过正式域名使用固定读者登录，连续浏览首页、书库、学者、策划、观点检索。首轮两题首段分别约 6.66 和 4.92 秒，均完成并显示 10 条结果，退出 204。登录前匿名会话探测和无凭据续期分别为 401 和 400，两者不属于限流。该次浏览未见 429 或 503。只代表 Mac 访问公网当次结果。
