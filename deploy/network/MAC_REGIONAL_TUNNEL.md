# Mac 上的书库公网连接

书库在 Mac 上运行。两个连接器复用书库原有的 Cloudflare Tunnel，走香港出口。两个本机 UDP 端口只监听 IPv6 回环地址 `::1`。现有的洛杉矶连接器另走以太网出口，香港线路中断时仍可接收请求。

## 核对当前线路

在 Mac 上运行下面的命令。59571 和 59572 是香港连接器的指标端口，59475 是原有连接器的端口。机房指标值为 1 表示当前连接有效。连续查看请求计数，可判断哪台连接器接收了公网请求。

```sh
for port in 59571 59572 59475; do
  echo "$port"
  curl -fsS "http://127.0.0.1:$port/metrics" |
    grep -E '^cloudflared_tunnel_(total_requests |server_locations\{.*\} 1$)'
done
```

## 恢复本机服务

Mac 的运行目录是 `~/.local/share/stl/native-lan-20261122`。本机转发程序和两个香港连接器由三个独立的 launchd 作业管理。先按[Mac 开机恢复](../macos/BOOT_RECOVERY.md)核对当前运行域。对应的备份保存在运行目录的 `private/mac-regional-tunnel/recovery/`。洛杉矶继续使用独立的 `com.winston.stl.mac-public-tunnel` 服务。

转发程序读取本机 `private/mac-regional-tunnel/relay.json`，按指定名称从本地供应商文件取出出口配置。每条线路用 `provider` 指定供应商文件，`proxy` 指定出口名称。Cloudflare 对端地址、回环端口和传输版本分别由 `edge`、`local_port` 和 `udp_over_tcp_version` 指定。连接器名称用 `name`，指标端口用 `metrics_port`。顶层 `mihomo` 是可执行文件路径，`routes` 是线路列表。凭据留在本机。转发程序在运行期间读取供应商文件的更新，已有连接器失联时由 Cloudflare 尝试其他副本。

在仓库根目录运行以下命令，可以重新生成三份服务配置，在新目录内逐份与备份比较。已部署的转发程序与仓库的 `deploy/network/mac-tunnel-relay.py` 对应。

```sh
stl_runtime="$HOME/.local/share/stl/native-lan-20261122"
stl_output="$(mktemp -d)"
"$stl_runtime/runtime/venv/bin/python" deploy/network/mac-tunnel-launchagents.py \
  --runtime "$stl_runtime" \
  --token-file "$stl_runtime/private/mac-public-tunnel/connector.token" \
  --output "$stl_output"
diff -r "$stl_runtime/private/mac-regional-tunnel/recovery" "$stl_output"
```

需要立即退回洛杉矶时，仅停止两个新增的香港连接器。恢复香港服务时，按当前运行域从 `/Library/LaunchDaemons`（系统接管后）或 `~/Library/LaunchAgents`（旧登录模式）载入对应 plist，避免两个域同时运行。操作前后都可用上面的请求计数和书库健康接口核验实际流量。[书库健康接口](https://books.winstonmo.com/api/ready/)
