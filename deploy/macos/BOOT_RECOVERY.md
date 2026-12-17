# Mac 书库无人值守启动

运行目录为 `~/.local/share/stl/native-lan-20261122`。正式站共 27 个进程组，含本机 19 项、公网 Web、API、Nginx、MCP，以及转发程序和 3 个隧道连接器。系统通过 `/Library/LaunchDaemons` 在启动时加载它们，进程使用书库所有者的普通账户权限。进程在登录前即可启动，访问网络卷和读取正文要分别验证。Lima 仍随登录启动，旧容器继续暂停，独立试验库和回退站不参与生产启动。

## 仓库副本与正式机

仓库中的 `stl_storage.py.example` 和 `stl-storage.patch.example` 使用无效的示例地址。部署前在受限目录中分别复制为 `stl_storage.py` 和 `stl-storage.patch`，把两处 `nas.example.invalid:/example/storage/` 换成已经核实的同一 NFS 来源，保留末尾斜杠。不要覆盖已有本机配置。补丁面向更新前的启动文件，已应用的机器无需重复操作。

运行启动检查和配套离线测试需要部署机的 `ops/service.py` 及其 Python 环境。该文件、实际挂载来源、启动项副本和检查回执只保存在部署机。公网调度使用 `public_scheduler_settings.py`，其中包含 STL Intelligent 队列检查和 R2 副本轮换。

## 接管和复查

只有管理员确认系统安装后才会进行交接。授权期间，登录域的 `com.winston.stl.pending-check` 每 30 秒核对系统服务是否已安装，间隔约三分钟检查一次书库。它只在两个辅助服务已注册且 29 份系统 plist 与备份目录中的预期文件逐字匹配、所有者均为 root 时才归档原登录项，随后自身退出。以 `private/boot-recovery-20261213-0047/handover.ok`、系统文件和实际加载状态核实完成情况。

安装时仅立即加载系统检查服务和防止空闲休眠的服务。已有的 27 个进程组由本次登录会话继续托管，避免并行启动两份数据库和任务消费者。确认系统配置完整后，安装程序的 retire 步骤归档原登录项。随后应正常重启完成交接。首次重启前仅注销会结束当前登录项，系统配置要到开机才加载。

重启后在登录窗口停留约 10 分钟，给每隔三分钟执行的检查留出时间。可从其他设备访问正式首页与 `/api/ready/`，在已经登录的读者浏览器打开书籍。登录后运行以下只读命令。

```sh
cd "$HOME/.local/share/stl/native-lan-20261122"
sysctl -n kern.bootsessionuuid
cat "operations-records/boot-health/$(sysctl -n kern.bootsessionuuid).before-login.json"
cat operations-records/boot-health/latest.json
launchctl print system/com.winston.stl.native-lan.postgres
launchctl print system/com.winston.stl.boot-health
```

* 核对 boot_id 和本次开机 UUID。domain 为 system 时，检查对象是系统服务。安装当次保留 gui 域。检查完成时间超过两次周期时应核对检查器自身。
* core_ready 为真表示服务检测通过且至少一条公网隧道连通。core_ready_without_desktop_at 记录检查首尾均没有桌面用户时的首次成功时间。未记录该时间时，不能认定已验证登录前恢复。
* ok 为真还要求三条隧道全部就绪。tunnels_up 显示可用线路，last_failure 保留本次启动最近一次未通过的检查。只出现 hk-a 或 hk-b 故障时，结合 site_reachable 和其他线路判断影响。
* 每次开机及此后每 180 秒检查进程、存储、数据库就绪接口、内外网入口、匿名 MCP 鉴权、Redis 消费者、文档预览、搜索、OCR、推理和连接器状态。mounts 表示五个 NFS 挂载源匹配。nas 表示逐卷尝试列目录成功。来源不符或缺挂载时不发起正文读取。目录访问失败单独报告，保留阅读测试。
* 每次开机用固定测试读者分别通过内网和正式域名验证已发布书籍。pdf 和 public_pdf 要求 HTTP 206、正确的 Content-Range、完整的 4096 字节和 PDF 文件头。in_book_search 和 public_in_book_search 检查原句是否命中预期页。两侧的 reader_attempt 和 public_reader_attempt 记录最近一次实际测试，PDF 失败时仍检查检索。检查后退出本次测试会话，退出失败会显示 LogoutFailed。公网测试由书库 Mac 发起。该测试不写入 NAS，也不验证全书或全部馆藏。
* 每次开机另运行合成 OCR 与基础向量和重排样本。成功的功能检查在本次开机内复用，失败后至少间隔 15 分钟再试。verified_at 记录成功时间。自动检查不创建馆藏、不发布内容、不调用聊天模型，报告不含凭据和原文。
* 报告只写本机，按启动 UUID 更新 JSON 文件和 latest.json。系统检查首尾均没有桌面用户，且本次开机尚未观察到桌面登录时，另存该次结果至同一 UUID 的 .before-login.json。已观察到登录后，即使再注销，也不再更新该文件。缺少记录时不能据登录后的结果认定登录前已通过。服务本身由 launchd 保活。健康检查不会强制重启活跃数据库或工作进程。

## 2026 年 12 月 13 日首次启动实测

01:59:39 开机。02:12:04 至 02:12:10 的系统检查记录显示无人登录，27 个服务均在运行，内外网入口正常。02:02、02:05、02:09 和 02:12，macOS 的 tccd 拒绝后台书库 Python 的网络卷访问请求。原检查器在目录检查失败后跳过阅读。该次登录前记录已在本机单独保存。02:12 登录后，02:15:16 首次记录核心检查通过。两条香港线路有掉线，洛杉矶线路可用。

本次保留已有权限，拆分目录、阅读及检索检查并增加公网读书测试。下次启动要核对登录前的两组实际阅读结果和目录检查。即使阅读成功，也要单独处理仍然失败的存储检查。

## 启动依赖

`stl_storage.py` 与 `stl-storage.patch` 同时部署。内外网 API、MCP 和六个后台进程组使用同一把本机文件锁。只有持锁进程可以执行挂载，失败退避至最多 30 秒。五个 NFS 目标及来源逐一校验。发现挂载源不符、符号链接或底层目录已有本机文件时停止进入业务流程，保留文件交由维护人员核对。NAS 在线期间不可直接卸载业务目录。

本机地址和 NAS 地址需保持稳定。启动盘须可在无桌面用户时解锁。不要把磁盘密码、令牌或恢复密钥写入启动项。服务日志沿用原路径，启动项只引用本机已经存在的凭据文件。遥测和业务日志不要加入版本库。

## 安装与回退

安装器使用现有 27 个启动项的逐字备份作为输入。变更前在运行目录的 private 下建立限制访问的备份目录，保留 agents、daemons、original 等子目录和数据库恢复点。安装步骤依次为 prepare、install、验证系统服务、retire。运行时使用部署目录的 `runtime/venv/bin/python -B ops/stl_boot_install.py`，其后接步骤名和备份目录路径。仅 install、rollback 通过 macOS 对话框请求系统授权。请在安装前确认当前进程域，避免重复安装。

如须撤回启动项，使用 rollback 和该次备份路径。程序只处理校验一致的目标文件，恢复原登录项，当前服务保持至重启。回退启动项不会改动 FileVault 或业务数据。NAS 启动逻辑可独立回退，按备份的 original/service.py 与 original/serve.py 核对后恢复对应文件。不要恢复数据库来撤回启动配置。
