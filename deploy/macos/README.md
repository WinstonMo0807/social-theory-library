# Mac 公网策展 MCP

书库的公网域名是 `books.winstonmo.com`。Nginx 的 `/mcp` 和 `/mcp/uploads/` 在 Mac 上使用同一个上游 `http://127.0.0.1:58983`。局域网服务使用 58982。公网服务器沿用已登记客户端的凭证摘要和现有权限。普通读者给外部模型签发的凭证由 Django 的 `/api/reading/library-tools/v1/` 核验。

启动域及交接状态见[Mac 开机恢复](BOOT_RECOVERY.md)。本机运行目录为 `~/.local/share/stl/native-lan-20261122`。公网授权文件位于其下的 `private/mcp-config/public-auth.json`，由部署人员从已登记的公网服务配置转入，权限为 0600。允许的 Host 为 `books.winstonmo.com`，允许的 Origin 为 `https://books.winstonmo.com`。实际授权文件和客户端密钥保存在部署机。

启动项 `com.winston.stl.public.mcp` 通过运行目录的 `runtime/venv/bin/python` 执行 `ops/public_mcp.py`。维护时将本目录的同名启动程序同步到该路径。MCP 程序来自仓库的 `tools/stl_mcp/`。

切换前，先对 58983 发送已登记客户端的 `initialize`、`tools/list` 和 `stl_read_sources` 请求，保留公网 Host。将读出的版本、页码和原文摘要与读者页核对。然后将公网 Nginx 两处 MCP 上游一起改为 58983，执行配置检查和平滑重载。最后用同一客户端经公网重做检查，并核实未带凭证的调用返回 401。
