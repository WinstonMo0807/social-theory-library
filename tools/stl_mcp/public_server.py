"""Authenticated single-user Streamable HTTP; no account/OAuth impersonation.

The server stores only random bearer digests and explicit lifetime policies. Requests
re-read that file, so removing/rotating a token revokes it without a restart.
Credentials never enter tool arguments, URLs, responses or request logs.
"""
import asyncio
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import time

from strict_tool_arguments import DuplicateJSONKeyError, strict_json_loads

MAX_BODY = 2_000_000
MAX_UPLOAD_BODY = 8 * 1024 * 1024
UPLOAD_PATH = re.compile(r"/mcp/uploads/([0-9a-f-]{36})/([0-9a-f-]{36})(?:/([0-9]{1,4}))?")


class ProtectedMCP:
    def __init__(self, app, config_path, upload_handler=None, upload_max_body=MAX_UPLOAD_BODY):
        self.app = app
        self.config_path = Path(config_path)
        self.capacity = asyncio.Semaphore(2)
        self.upload_max_body = upload_max_body
        self.upload_handler = upload_handler
        self.read_config()  # fail before listening if auth has not been configured

    def read_config(self):
        raw = self.config_path.read_bytes()
        if len(raw) > 32768:
            raise ValueError("MCP authentication configuration is too large")
        config = json.loads(raw)
        # Preserve existing expiring clients; persistent credentials must be
        # explicitly configured by the trusted operator, never by an MCP tool.
        tokens = config.get("tokens", [config])
        if not isinstance(tokens, list) or not 1 <= len(tokens) <= 8 or not config.get("allowed_hosts"):
            raise ValueError("MCP requires explicit hosts and bounded credentials")
        for token in tokens:
            if not isinstance(token, dict):
                raise ValueError("Invalid MCP credential")
            digest = token.get("token_sha256", "")
            if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError("MCP requires a SHA-256 bearer digest")
            expiry = token.get("expires_at")
            if token.get("persistent") is True:
                if "expires_at" not in token or expiry is not None:
                    raise ValueError("Persistent MCP credentials require explicit null expiry")
            elif type(expiry) not in (int, float) or not math.isfinite(expiry):
                raise ValueError("MCP requires an explicit credential lifetime")
        config["_tokens"] = tokens
        return config

    async def response(self, send, status, code, data=None):
        body = json.dumps(data if data is not None else {"error": code}, ensure_ascii=False, separators=(",", ":")).encode()
        headers = [(b"content-type", b"application/json"), (b"cache-control", b"no-store"),
                   (b"x-content-type-options", b"nosniff")]
        if status == 401:
            headers.append((b"www-authenticate", b'Bearer realm="STL MCP"'))
        if status == 429:
            headers.append((b"retry-after", b"2"))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        upload = UPLOAD_PATH.fullmatch(scope.get("path", "")) if self.upload_handler else None
        if scope.get("path") != "/mcp" and not upload:
            return await self.response(send, 404, "not_found")
        try:
            config = self.read_config()
        except (OSError, ValueError, TypeError):
            return await self.response(send, 503, "authentication_unavailable")
        headers = scope.get("headers", [])
        values = {}
        for name in (b"authorization", b"host", b"origin", b"content-length"):
            matches = [value for key, value in headers if key.lower() == name]
            if len(matches) > 1:
                return await self.response(send, 400, "ambiguous_headers")
            values[name] = matches[0] if matches else b""
        authorization = values[b"authorization"]
        if not authorization.startswith(b"Bearer ") or not 20 <= len(authorization) <= 512:
            return await self.response(send, 401, "unauthorized")
        digest = hashlib.sha256(authorization[7:]).hexdigest()
        now = time.time()
        authorized = False
        for token in config["_tokens"]:
            matches = secrets.compare_digest(digest, token["token_sha256"])
            authorized |= matches and (token.get("persistent") is True or now < token["expires_at"])
        if not authorized:
            return await self.response(send, 401, "unauthorized")
        host = values[b"host"].decode("ascii", errors="replace").casefold()
        if host not in config["allowed_hosts"]:
            return await self.response(send, 421, "untrusted_host")
        origin = values[b"origin"].decode("ascii", errors="replace")
        if origin and origin not in config.get("allowed_origins", []):
            return await self.response(send, 403, "untrusted_origin")
        content_length = values[b"content-length"]
        maximum = self.upload_max_body if upload else MAX_BODY
        if content_length and (len(content_length) > 10 or not content_length.isdigit() or int(content_length) > maximum):
            return await self.response(send, 413, "request_too_large")
        methods = {"PUT"} if upload and upload[3] is not None else {"GET"} if upload else {"GET", "POST", "DELETE"}
        if scope.get("method") not in methods:
            return await self.response(send, 405, "method_not_allowed")
        if self.capacity.locked():
            return await self.response(send, 429, "busy")
        # The SDK separately bounds chunked bodies. Session/JSON parsing happens
        # only after token, host and Origin checks, with no browser cookie auth.
        async with self.capacity:
            if upload:
                body = bytearray()
                if scope["method"] == "PUT":
                    while True:
                        event = await receive()
                        if event["type"] == "http.disconnect":
                            return
                        body.extend(event.get("body", b""))
                        if len(body) > self.upload_max_body:
                            return await self.response(send, 413, "request_too_large")
                        if not event.get("more_body", False):
                            break
                try:
                    result = await self.upload_handler(upload[1], upload[2], int(upload[3]) if upload[3] is not None else None,
                                                       bytes(body) if scope["method"] == "PUT" else None)
                    return await self.response(send, 200, "ok", result)
                except Exception as error:
                    status = getattr(error, "status_code", 403 if isinstance(error, PermissionError) else 409 if isinstance(error, ValueError) else 503)
                    detail = getattr(error, "data", str(error)[:1200] if status in {403, 409} else "上传服务暂时不可用；保留原请求编号并查询续传状态。")
                    return await self.response(send, status, "upload_failed", {"ok": False, "code": "upload_failed",
                                               "detail": detail})
            if scope["method"] == "POST":
                # Buffer only the bounded JSON-RPC envelope after auth.  Parsing
                # with duplicate-key rejection closes the gap where ordinary
                # json.loads would silently retain the last academic field.
                body = bytearray()
                while True:
                    event = await receive()
                    if event["type"] == "http.disconnect":
                        return
                    body.extend(event.get("body", b""))
                    if len(body) > MAX_BODY:
                        return await self.response(send, 413, "request_too_large")
                    if not event.get("more_body", False):
                        break
                try:
                    strict_json_loads(bytes(body))
                except DuplicateJSONKeyError:
                    return await self.response(send, 400, "duplicate_json_key")
                except (TypeError, ValueError, json.JSONDecodeError):
                    return await self.response(send, 400, "invalid_json")

                delivered = False

                async def buffered_receive():
                    nonlocal delivered
                    if delivered:
                        return {"type": "http.request", "body": b"", "more_body": False}
                    delivered = True
                    return {"type": "http.request", "body": bytes(body), "more_body": False}

                return await self.app(scope, buffered_receive, send)
            return await self.app(scope, receive, send)


def create_app():
    from server import mcp
    from mcp.server.transport_security import TransportSecuritySettings
    path = os.environ["STL_MCP_HTTP_AUTH_FILE"]
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    application = mcp.streamable_http_app(streamable_http_path="/mcp", json_response=True, stateless_http=True,
        max_request_body_size=MAX_BODY, transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=config["allowed_hosts"], allowed_origins=config.get("allowed_origins", [])))
    async def upload_handler(request_id, file_id, index, content):
        from server import bridge
        return await asyncio.to_thread(bridge().upload_http, request_id, file_id, index, content)
    from server import bridge
    from django.conf import settings
    bridge()  # Use the same configured chunk size as the website.
    return ProtectedMCP(application, path, upload_handler, settings.MAX_UPLOAD_CHUNK_BYTES)


if __name__ == "__main__":
    import uvicorn
    # No container host port is published; the existing Nginx terminates this
    # internal HTTP hop behind Cloudflare's HTTPS endpoint.
    uvicorn.run(create_app(), host="0.0.0.0", port=18982, workers=1, proxy_headers=False, access_log=False)
