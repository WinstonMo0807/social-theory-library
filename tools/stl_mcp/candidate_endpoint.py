"""Trusted local candidate endpoints; never fall back to production credentials."""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit


def loopback_url(value, path):
    url = urlsplit(value)
    if (url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1"}
            or not url.port or url.path.rstrip("/") != path or url.username or url.password
            or url.query or url.fragment):
        raise ValueError("候选入口须为显式端口的本机回环HTTP地址，路径为" + path)
    return value.rstrip("/")


def configuration(path):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if value.get("contract_version") != "stl.mac-intelligence.v1":
        raise ValueError("候选配置契约不匹配。")
    value["mcp_url"] = loopback_url(value["mcp_url"], "/mcp")
    return value


def candidate_token():
    token = os.environ.get("STL_CANDIDATE_MCP_TOKEN", "")
    if not token:
        raise ValueError("候选MCP需要独立的STL_CANDIDATE_MCP_TOKEN，不复用生产钥匙串。")
    return token
