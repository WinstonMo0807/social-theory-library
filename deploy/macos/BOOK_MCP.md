# Mac 上更新单书策展 MCP

脚本适用于已部署在 Mac 上的公网 MCP。只替换本次改动的 Python 模块。运行时按 23129e4 的文件摘要检查原程序、启动脚本和两个共用模块。已有本机改动、同名新文件、不同版本或启动域不明确时会停止。请先核实差异，不要强制覆盖。原有数据库备份、依赖、配置、代理、网站、任务队列和局域网进程均不改动。

请从本次已核对来源的仓库或解压目录根部，用书库运行账户在 Mac 终端执行。独立包需保留这里的目录结构，包含本脚本和 tools/stl_mcp 下的 bridge.py、domain.py、server.py、book_workspace.py、book_targets.py、curation_pages.py、public_server.py 和 strict_tool_arguments.py。最后两项仅供核对。

~~~sh
python3 deploy/macos/update_book_mcp.py
~~~

默认仅预检。它在书库虚拟环境中隔离加载升级包并检查工具注册，确认唯一在运行的公网 MCP 启动项，并检查本机 58983 和公网 HTTPS 的匿名请求均返回 401。脚本不读取客户端凭据，也不会尝试保存草稿。

确认已有备份可用，在没有正在上传、保存草稿等请求的维护窗口执行更新。切换会短暂中断 MCP 连接。如果预检显示 system 域，需要具备重启该服务的现有管理员授权，可先在同一个 Mac 终端执行 sudo -v。脚本仅通过 sudo -n 检查授权和重启系统域下的单项服务，不提示输入密码。gui 域不需要此授权。禁止用 sudo 运行整个脚本。

~~~sh
python3 deploy/macos/update_book_mcp.py --apply
~~~

原有文件保存在运行目录 private 下打印出的 book-mcp- 开头的独立目录。文件逐个原子替换。重启后检查进程号已变更，并复查匿名鉴权。切换失败时脚本会尝试恢复本次替换的文件，已触发重启时还会重启旧程序。若操作系统中断或恢复失败，保留备份与终端输出，核对当前文件和服务状态再继续。

使用已登记的测试管理员客户端重新连接公网，依次检查 initialize、tools/list、stl_get_book_workspace 的概览和子页查询，并对照原有 stl_get_curation_context 的同书同版本结果。匿名鉴权检查无法证明已授权工具能读到书目。若上线后需退回旧程序，使用同一升级包和实际备份目录名执行下面的命令。程序只接受本次包的现状和匹配基线的备份。

~~~sh
python3 deploy/macos/update_book_mcp.py --rollback book-mcp-xxxxxxxx
~~~

在仓库根部运行离线测试。测试只处理临时目录和模拟的服务状态。

~~~sh
python3 -B -m unittest discover -s deploy/macos -p test_update_book_mcp.py
~~~
