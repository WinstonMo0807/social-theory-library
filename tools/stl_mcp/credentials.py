"""Credential helper for macOS Keychain or the existing Windows DPAPI vault.

Use only as a credential helper, not as a diagnostic command. It deliberately
prints a secret-bearing JSON object to its caller's pipe, never to a log.
"""
import json
import os
import subprocess
import sys
from pathlib import Path


def read_token():
    supplied = os.environ.get("STL_MCP_TOKEN")
    if supplied:
        return supplied
    if sys.platform == "darwin":
        result = subprocess.run(["/usr/bin/security", "find-generic-password", "-s",
            "org.winston.stl.mcp", "-a", "Winston", "-w"], capture_output=True, check=False, timeout=20)
        if result.returncode or not result.stdout.strip():
            raise RuntimeError("STL钥匙串凭据不可用。")
        return result.stdout.decode("utf-8").strip()
    if sys.platform != "win32":
        raise RuntimeError("此平台须由受信启动环境提供STL_MCP_TOKEN。")
    import win32crypt
    path = Path(os.environ.get("STL_MCP_TOKEN_FILE", Path(__file__).resolve().parents[2] / ".local/stl-mcp/public-token.dpapi"))
    return win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 0)[1].decode("ascii")


if __name__ == "__main__":
    print(json.dumps({"Authorization": "Bearer " + read_token()}))
