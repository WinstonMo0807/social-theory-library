"""Start the public curation MCP on the Mac's loopback listener."""
import json
import os
from pathlib import Path
import sys

ROOT = Path.home() / ".local/share/stl/native-lan-20261122"
RELEASE = ROOT / "private/assistant-release-20261129"
PUBLIC_HOST = "books.winstonmo.com"


def main():
    sys.path.insert(0, str(ROOT / "ops"))
    from service import mounted, webenv

    config_dir = ROOT / "private/mcp-config"
    auth_file = config_dir / "public-auth.json"
    auth = json.loads(auth_file.read_text())
    if auth.get("allowed_hosts") != [PUBLIC_HOST] or auth.get("allowed_origins") != ["https://" + PUBLIC_HOST]:
        raise ValueError("公网 MCP 的主机名或来源配置不符。")
    mounted()
    env = {**os.environ, **webenv(), "DJANGO_SETTINGS_MODULE": "config.settings",
           "PYTHONPATH": os.pathsep.join(str(RELEASE / name) for name in ("mcp", "api")),
           "STL_MCP_BACKEND": "django", "STL_MCP_CONFIG": str(config_dir / "runtime.json"),
           "STL_MCP_HTTP_AUTH_FILE": str(auth_file), "STL_MCP_STATE_DIR": str(ROOT / "private/mcp-state")}
    os.chdir(RELEASE / "mcp")
    os.execve(sys.executable, [sys.executable, "-m", "uvicorn", "public_server:create_app",
                              "--factory", "--host", "127.0.0.1", "--port", "58983", "--no-access-log"], env)


if __name__ == "__main__":
    main()
