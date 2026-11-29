"""Candidate-only HTTP relay recording the real gateway's unchanged body bytes.

Private, per-attempt request/response bytes include auxiliary compression calls.
JSON sizes are accounting evidence, NOT tokenizer counts. No headers are saved.
Nothing is installed in the personal Hermes tree. The CLI delegates generation to
another process, so observation must sit on that process's configured HTTP route.
"""
from contextlib import closing, contextmanager
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import threading
import time
from urllib.parse import urlsplit

import httpx


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def private_write(path, raw):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(raw)
    path.chmod(0o400)


def request_accounting(raw, capacity):
    """Best-effort metadata only; malformed requests still reach the real upstream."""
    try:
        return _request_accounting(raw, capacity)
    except (ValueError, TypeError, AttributeError, RecursionError) as exc:
        return {"accounting_unavailable": True, "accounting_error_type": type(exc).__name__,
                "declared_context_capacity": capacity, "token_count": None,
                "token_count_source": "not_tokenized_by_observer"}


def clamp_output_budget(raw, budget):
    """Return a candidate-only request copy with a fixed output budget.

    The normal observer is byte-transparent.  A budget is an explicit opt-in
    for the isolated candidate route because Hermes may enlarge a truncation
    retry after the profile has been loaded.  Only recognised chat-completion
    output fields are changed.  Malformed requests continue upstream unchanged
    so the provider remains responsible for their validation.
    """
    if budget is None:
        return raw, {"enabled": False, "adjusted": False}
    if type(budget) is not int or not 1 <= budget <= 8192:
        raise ValueError("候选转发输出预算须为1–8192整数。")
    try:
        body = json.loads(raw)
    except (TypeError, ValueError):
        return raw, {"enabled": True, "adjusted": False, "reason": "malformed_json"}
    if not isinstance(body, dict):
        return raw, {"enabled": True, "adjusted": False, "reason": "non_object_json"}
    changed = False
    for key in ("max_tokens", "max_completion_tokens"):
        value = body.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > budget:
            body[key] = budget
            changed = True
    if not changed:
        return raw, {"enabled": True, "adjusted": False, "budget": budget}
    return encoded(body), {"enabled": True, "adjusted": True, "budget": budget}


def _request_accounting(raw, capacity):
    body = json.loads(raw)
    if not isinstance(body, dict):
        raise TypeError('Request is not an object')
    messages = body.get("messages", [])
    tools = body.get("tools", [])
    if (not isinstance(messages, list) or not isinstance(tools, list)
            or any(not isinstance(m, dict) or not isinstance(m.get('role'), str) for m in messages)
            or any(not isinstance(t, dict) or not isinstance(t.get('function'), dict) for t in tools)):
        raise TypeError('Request components cannot be accounted')
    roles = {}
    per_message = []
    for index, message in enumerate(messages):
        data = encoded(message)
        role = message.get("role", "unknown")
        roles[role] = roles.get(role, 0) + len(data)
        per_message.append({"index": index, "role": role, "json_bytes": len(data),
                            "sha256": digest(data), "tool_call_id": message.get("tool_call_id")})
    output = {key: body[key] for key in ("max_tokens", "max_completion_tokens") if key in body}
    return {"accounting_unavailable": False, "model": body.get("model"), "stream": body.get("stream", False),
        "declared_context_capacity": capacity, "explicit_output_budget": output,
        "output_budget_origin": "request" if output else "server_default_unknown_to_observer",
        "token_count": None, "token_count_source": "not_tokenized_by_observer",
        "sampling": {k: body[k] for k in ("temperature", "top_p", "top_k", "min_p",
            "presence_penalty", "frequency_penalty", "repetition_penalty") if k in body},
        "message_count": len(messages), "message_json_bytes_by_role": roles, "messages": per_message,
        "tool_count": len(tools), "tool_names": [t.get("function", {}).get("name") for t in tools],
        "tools_json_bytes": len(encoded(tools)), "tools_sha256": digest(encoded(tools)),
        "size_accounting": "canonical UTF-8 JSON per component; excludes chat-template tokens"}


def response_accounting(raw, content_type):
    """Extract only reported usage/error/finish reasons; never infer prompt tokens."""
    packets = []
    if "text/event-stream" in content_type:
        for line in raw.splitlines():
            if line.startswith(b"data:") and line[5:].strip() != b"[DONE]":
                try:
                    packets.append(json.loads(line[5:]))
                except ValueError:
                    pass
    else:
        try:
            packets.append(json.loads(raw))
        except ValueError:
            pass
    return {"reported_usage": [p["usage"] for p in packets if isinstance(p, dict) and p.get("usage")],
        "reported_errors": [{k: p[k] for k in ("error", "detail") if k in p}
                            for p in packets if isinstance(p, dict) and ("error" in p or "detail" in p)],
        "finish_reasons": [c["finish_reason"] for p in packets
                           if isinstance(p, dict) and isinstance(p.get("choices"), list)
                           for c in p["choices"] if isinstance(c, dict) and c.get("finish_reason")]}


class Attempt:
    def __init__(self, root, number, request, capacity, *, original_body=None, output_budget=None):
        self.prefix = root / f"{number:04d}"
        self.started = time.monotonic()
        self.done = False
        self.error = None
        self.status = None
        self.content_type = ""
        # OpenAI's JSON requests are already buffered. Never consume an arbitrary stream.
        raw = request.content
        original = raw if original_body is None else original_body
        private_write(self.prefix.with_suffix(".request.body"), raw)
        private_write(self.prefix.with_suffix(".request.json"), encoded({
            "attempt": number, "observed_at_unix": time.time(),
            "native_work_class": "background" if request.headers.get("X-STL-Work-Class") == "background" else "online",
            "request_bytes": len(raw), "request_sha256": digest(raw),
            "original_request_bytes": len(original), "original_request_sha256": digest(original),
            "output_budget_policy": {"enabled": output_budget is not None,
                                      "budget": output_budget,
                                      "adjusted": original != raw},
            **request_accounting(raw, capacity)}))
        if original != raw:
            private_write(self.prefix.with_suffix(".request.original.body"), original)
        self.body_path = self.prefix.with_suffix(".response.body")
        self.stream = os.fdopen(os.open(self.body_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")

    def received(self, response):
        self.status = response.status_code
        self.content_type = response.headers.get("content-type", "")

    def chunk(self, value):
        # A recording failure after dispatch must not replace the provider response.
        if not self.error:
            try:
                self.stream.write(value)
                self.stream.flush()
            except OSError as exc:
                self.error = type(exc).__name__

    def finish(self, state, error=None):
        if self.done:
            return
        self.done = True
        try:
            self.stream.close()
            self.body_path.chmod(0o400)
            raw = self.body_path.read_bytes()
            private_write(self.prefix.with_suffix(".response.json"), encoded({
                "state": state, "transport_error_type": error, "capture_error_type": self.error,
                "status": self.status, "elapsed_seconds": round(time.monotonic() - self.started, 3),
                "response_bytes": len(raw), "response_sha256": digest(raw),
                **response_accounting(raw, self.content_type)}))
        except (OSError, ValueError):
            # Missing terminal metadata makes the capture incomplete, never a successful receipt.
            pass


@contextmanager
def observe(directory, api_url, capacity, listen_url, token, output_budget=None):
    """A fixed loopback route survives CLI/gateway process separation and resume.

    No redirects, retries or token repair.  By default request bodies are
    byte-transparent.  ``output_budget`` is an explicit candidate-only
    resource policy that clamps chat-completions output fields before the
    upstream request and records both bodies in the private receipt.
    The private candidate credential is required; unrelated routes are rejected.
    """
    source, listen = urlsplit(api_url), urlsplit(listen_url)
    for url in (source, listen):
        if (url.scheme != 'http' or url.hostname != '127.0.0.1' or url.path.rstrip('/') != '/v1'
                or url.username or url.password or url.query or url.fragment or url.port is None):
            raise ValueError('Observation relay requires explicit IPv4 loopback /v1 endpoints')
    if not token:
        raise ValueError('Observation relay requires a candidate credential')
    root = Path(directory)
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    lock, number = threading.Lock(), 0
    hop_headers = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization',
                   'te', 'trailer', 'transfer-encoding', 'upgrade', 'host'}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *args):
            pass  # Do not log credentials, queries, or source text.

        def relay(self):
            nonlocal number
            self.close_connection = True
            if not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + token):
                self.send_error(401)
                return
            if (self.command, self.path) not in {('POST', '/v1/chat/completions'),
                                                ('GET', '/v1/models'), ('GET', '/health')}:
                self.send_error(404)
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
            except ValueError:
                length = -1
            if self.headers.get('Transfer-Encoding') or not 0 <= length <= 16 * 1024 * 1024:
                self.send_error(413)
                return
            self.connection.settimeout(600)
            body = self.rfile.read(length)
            if len(body) != length:
                self.send_error(400)
                return
            effective_body, budget_meta = (clamp_output_budget(body, output_budget)
                                          if self.command == 'POST'
                                          else (body, {"enabled": False, "adjusted": False}))
            destination = api_url.rstrip('/').removesuffix('/v1') + self.path
            headers = {k: v for k, v in self.headers.items() if k.lower() not in hop_headers}
            if effective_body != body:
                headers['Content-Length'] = str(len(effective_body))
            attempt, headers_sent = None, False
            try:
                with httpx.Client(timeout=600, follow_redirects=False, trust_env=False) as client:
                    request = client.build_request(self.command, destination, headers=headers, content=effective_body)
                    if self.command == 'POST':
                        with lock:
                            number += 1
                            attempt = Attempt(root, number, request, capacity,
                                              original_body=body,
                                              output_budget=budget_meta.get("budget"))
                    with closing(client.send(request, stream=True)) as response:
                        if attempt:
                            attempt.received(response)
                        self.send_response_only(response.status_code)
                        for key, value in response.headers.multi_items():
                            if key.lower() not in hop_headers:
                                self.send_header(key, value)
                        # Close-delimited streaming avoids buffering and preserves all body bytes.
                        self.send_header('Connection', 'close')
                        self.end_headers()
                        headers_sent = True
                        for chunk in response.iter_raw():
                            if attempt:
                                attempt.chunk(chunk)
                            self.wfile.write(chunk)
                            self.wfile.flush()
                        if attempt:
                            attempt.finish('stream_exhausted')
            except Exception as exc:
                if attempt:
                    attempt.finish('relay_error', type(exc).__name__)
                if not headers_sent:
                    self.send_error(502, 'Candidate observation relay failed')

        do_GET = relay
        do_POST = relay

    server = ThreadingHTTPServer((listen.hostname, listen.port), Handler)
    server.daemon_threads = True
    worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True)
    worker.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/v1'
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def capture_manifest(directory):
    root = Path(directory)
    requests = sorted(root.glob("*.request.json"))
    return {"directory": str(root), "attempt_count": len(requests),
        "terminal_receipt_count": len(list(root.glob("*.response.json"))),
        "files": [{"name": p.name, "bytes": p.stat().st_size, "sha256": digest(p.read_bytes())}
                  for p in sorted(root.glob("*")) if p.is_file()],
        "exact_failed_prompt_tokens": "unknown_unless_reported_by_server"}
