"""Real loopback fixture + separate client process; no Hermes, models or outside network."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

import httpx

from hermes_wire_receipts import capture_manifest, clamp_output_budget, observe, request_accounting

TOKEN = 'private-fixture'
HEADERS = {'Authorization': 'Bearer ' + TOKEN}
BODY = b'{"model":"fixture", "messages":[{"role":"tool","tool_call_id":"original","content":"all original evidence"}], "tools":[], "max_tokens":8192}'


@contextmanager
def backend(callback):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        def log_message(self, *args): pass
        def do_POST(self): callback(self)
        def do_GET(self): callback(self)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/v1'
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def reply(handler, body, status=200):
    handler.send_response(status)
    handler.send_header('Content-Type', 'application/json')
    handler.send_header('Content-Length', str(len(body)))
    handler.send_header('X-Fixture', 'unchanged')
    handler.end_headers()
    handler.wfile.write(body)


class WireReceipts(unittest.TestCase):
    def test_opt_in_output_budget_clamps_only_recognized_fields(self):
        raw = b'{"model":"fixture","max_tokens":8192,"max_completion_tokens":4096,"temperature":0}'
        effective, meta = clamp_output_budget(raw, 1024)
        body = json.loads(effective)
        self.assertEqual(body["max_tokens"], 1024)
        self.assertEqual(body["max_completion_tokens"], 1024)
        self.assertEqual(body["temperature"], 0)
        self.assertTrue(meta["adjusted"])
        unchanged, meta = clamp_output_budget(b'{"model":"fixture","max_tokens":512}', 1024)
        self.assertEqual(unchanged, b'{"model":"fixture","max_tokens":512}')
        self.assertFalse(meta["adjusted"])

    def test_malformed_bodies_cross_process_unchanged_and_upstream_owns_422(self):
        bodies = [b'[]', b'null', b'broken JSON', b'{"messages":null}', b'{"messages":{}}',
                  b'{"messages":[5]}', b'{"messages":[{"role":[]}]}',
                  b'{"messages":[],"tools":[{"function":null}]}', b'\xff']
        output = b'{"detail":{"code":"upstream-invalid-request","message":"fixture 422"}}'
        seen = []
        def handle(h):
            seen.append(h.rfile.read(int(h.headers['Content-Length'])))
            reply(h, output, 422)
        with TemporaryDirectory() as temporary, backend(handle) as api:
            root = Path(temporary) / 'wire'
            with observe(root, api, 65536, 'http://127.0.0.1:0/v1', TOKEN) as proxy:
                for raw in bodies:
                    child = subprocess.run([sys.executable, '-c',
                        'import sys,httpx;r=httpx.post(sys.argv[1]+"/chat/completions",'
                        'content=sys.stdin.buffer.read(),headers={"Authorization":"Bearer private-fixture"},'
                        'trust_env=False);assert r.status_code==422;sys.stdout.buffer.write(r.content)', proxy],
                        input=raw, capture_output=True, timeout=10)
                    self.assertEqual(child.returncode, 0, child.stderr)
                    self.assertEqual(child.stdout, output)
            self.assertEqual(seen, bodies)
            self.assertEqual(capture_manifest(root)['attempt_count'], len(bodies))
            for number, raw in enumerate(bodies, 1):
                self.assertEqual((root / f'{number:04d}.request.body').read_bytes(), raw)
                self.assertEqual((root / f'{number:04d}.response.body').read_bytes(), output)
                meta = json.loads((root / f'{number:04d}.request.json').read_text())
                self.assertTrue(meta['accounting_unavailable'])
                self.assertIsNone(meta['token_count'])
                self.assertEqual(json.loads((root / f'{number:04d}.response.json').read_text())['status'], 422)

    def test_receipt_records_native_queue_without_saving_header_values(self):
        from hermes_wire_receipts import Attempt
        for raw, expected in [('background', 'background'), ('unknown-private-value', 'online')]:
            with self.subTest(raw=raw), TemporaryDirectory() as directory:
                root = Path(directory)
                request = httpx.Request('POST', 'http://127.0.0.1/v1/chat/completions', content=BODY,
                    headers={'X-STL-Work-Class': raw, 'Authorization': 'Bearer secret-fixture'})
                attempt = Attempt(root, 1, request, 65536)
                attempt.finish('test')
                value = (root / '0001.request.json').read_bytes()
                self.assertEqual(json.loads(value)['native_work_class'], expected)
                self.assertNotIn(b'unknown-private-value', value)
                self.assertNotIn(b'secret-fixture', value)

    def test_separate_gateway_process_bytes_and_422_are_observed_unchanged(self):
        seen = []
        output = b'{"detail":{"code":"context_budget","message":"fixture rejection"}}'
        def handle(h):
            seen.append((h.rfile.read(int(h.headers['Content-Length'])), h.headers['Authorization']))
            reply(h, output, 422)
        with TemporaryDirectory() as temporary, backend(handle) as api:
            root = Path(temporary) / 'wire'
            with observe(root, api, 65536, 'http://127.0.0.1:0/v1', TOKEN) as proxy:
                child = subprocess.run([sys.executable, '-c',
                    'import sys,httpx; r=httpx.post(sys.argv[1]+"/chat/completions",content=sys.stdin.buffer.read(),'
                    'headers={"Authorization":"Bearer private-fixture"},trust_env=False);'
                    'assert r.status_code==422;sys.stdout.buffer.write(r.content)', proxy],
                    input=BODY, capture_output=True, timeout=10)
            self.assertEqual(child.returncode, 0, child.stderr)
            self.assertEqual(child.stdout, output)
            self.assertEqual(seen, [(BODY, HEADERS['Authorization'])])
            self.assertEqual((root / '0001.request.body').read_bytes(), BODY)
            self.assertEqual((root / '0001.response.body').read_bytes(), output)
            meta = json.loads((root / '0001.response.json').read_text())
            self.assertEqual(meta['reported_errors'][0]['detail']['code'], 'context_budget')
            self.assertEqual(meta['status'], 422)
            self.assertEqual(capture_manifest(root)['attempt_count'], 1)
            for p in root.iterdir():
                self.assertNotIn(TOKEN.encode(), p.read_bytes())
                self.assertEqual(p.stat().st_mode & 0o777, 0o400)

    def test_stream_first_chunk_arrives_before_completion_and_sdk_preserves_usage(self):
        from openai import OpenAI
        release = threading.Event()
        chunks = [b'data: {"id":"fixture","choices":[{"index":0,"delta":{"content":"original"},"finish_reason":null}]}\n\n',
                  b'data: {"id":"fixture","choices":[],"usage":{"prompt_tokens":63016,"completion_tokens":9,"total_tokens":63025}}\n\n',
                  b'data: [DONE]\n\n']
        def handle(h):
            h.rfile.read(int(h.headers['Content-Length']))
            h.send_response(200)
            h.send_header('Content-Type', 'text/event-stream')
            h.send_header('Connection', 'close')
            h.end_headers()
            h.wfile.write(chunks[0])
            h.wfile.flush()
            self.assertTrue(release.wait(3), 'relay buffered the stream')
            for part in chunks[1:]:
                h.wfile.write(part)
                h.wfile.flush()
            h.close_connection = True
        with TemporaryDirectory() as temporary, backend(handle) as api:
            root = Path(temporary) / 'wire'
            with observe(root, api, 65536, 'http://127.0.0.1:0/v1', TOKEN) as proxy:
                with OpenAI(api_key=TOKEN, base_url=proxy, max_retries=0,
                            http_client=httpx.Client(trust_env=False)) as sdk:
                    with sdk.chat.completions.create(model='fixture', messages=[{'role':'user','content':'fixture'}],
                            stream=True, max_tokens=8192) as stream:
                        iterator = iter(stream)
                        self.assertEqual(next(iterator).choices[0].delta.content, 'original')
                        release.set()
                        self.assertEqual(list(iterator)[0].usage.prompt_tokens, 63016)
            self.assertEqual((root / '0001.response.body').read_bytes(), b''.join(chunks))
            meta = json.loads((root / '0001.response.json').read_text())
            self.assertEqual(meta['reported_usage'][0]['prompt_tokens'], 63016)
            self.assertEqual(meta['state'], 'stream_exhausted')

    def test_models_and_auth_scope_no_extra_tool_access(self):
        seen = []
        def handle(h):
            seen.append(h.path)
            reply(h, b'{"data":[{"id":"fixture"}]}')
        with TemporaryDirectory() as temporary, backend(handle) as api:
            root = Path(temporary) / 'wire'
            with observe(root, api, 65536, 'http://127.0.0.1:0/v1', TOKEN) as proxy:
                with httpx.Client(trust_env=False) as client:
                    self.assertEqual(client.get(proxy + '/models', headers=HEADERS).json()['data'][0]['id'], 'fixture')
                    self.assertEqual(client.post(proxy + '/chat/completions', content=BODY).status_code, 401)
                    self.assertEqual(client.post(proxy + '/other', content=BODY, headers=HEADERS).status_code, 404)
            self.assertEqual(seen, ['/v1/models'])
            self.assertEqual(capture_manifest(root)['attempt_count'], 0)

    def test_auxiliary_omitted_output_is_not_replaced_with_business_budget(self):
        raw = b'{"messages":[{"role":"user","content":"summary fixture"}]}'
        seen = []
        def handle(h):
            seen.append(h.rfile.read(int(h.headers['Content-Length'])))
            reply(h, b'{"choices":[{"finish_reason":"length"}],"usage":{"prompt_tokens":20,"completion_tokens":1024}}')
        with TemporaryDirectory() as temporary, backend(handle) as api:
            root = Path(temporary) / 'wire'
            with observe(root, api, 65536, 'http://127.0.0.1:0/v1', TOKEN) as proxy:
                httpx.post(proxy + '/chat/completions', content=raw, headers=HEADERS, trust_env=False)
            self.assertEqual(seen, [raw])
            meta = json.loads((root / '0001.request.json').read_text())
            self.assertEqual(meta['explicit_output_budget'], {})
            self.assertEqual(meta['output_budget_origin'], 'server_default_unknown_to_observer')
            response = json.loads((root / '0001.response.json').read_text())
            self.assertEqual(response['finish_reasons'], ['length'])

    def test_output_budget_accounting_and_endpoint_validation(self):
        result = request_accounting(BODY, 65536)
        self.assertEqual(result['explicit_output_budget'], {'max_tokens':8192})
        self.assertIsNone(result['token_count'])
        with TemporaryDirectory() as temporary:
            with self.assertRaises(ValueError):
                with observe(Path(temporary) / 'wire', 'https://example.com/v1', 65536,
                             'http://127.0.0.1:0/v1', TOKEN): pass

    def test_upstream_disconnect_is_not_a_complete_response(self):
        def handle(h):
            h.rfile.read(int(h.headers['Content-Length']))
            h.send_response(200)
            h.send_header('Content-Length', '1000')
            h.end_headers()
            h.wfile.write(b'original partial bytes')
            h.wfile.flush()
            h.close_connection = True
        with TemporaryDirectory() as temporary, backend(handle) as api:
            root = Path(temporary) / 'wire'
            with observe(root, api, 65536, 'http://127.0.0.1:0/v1', TOKEN) as proxy:
                with self.assertRaises(httpx.RemoteProtocolError):
                    httpx.post(proxy + '/chat/completions', content=BODY, headers=HEADERS, trust_env=False)
            meta = json.loads((root / '0001.response.json').read_text())
            self.assertEqual(meta['state'], 'relay_error')
            self.assertEqual(meta['transport_error_type'], 'RemoteProtocolError')
            self.assertEqual((root / '0001.response.body').read_bytes(), b'original partial bytes')

    def test_upstream_redirect_is_recorded_and_not_followed_by_relay(self):
        calls = []
        def handle(h):
            calls.append(h.path)
            h.rfile.read(int(h.headers['Content-Length']))
            h.send_response(307)
            h.send_header('Location', '/unexpected')
            h.send_header('Content-Length', '0')
            h.end_headers()
        with TemporaryDirectory() as temporary, backend(handle) as api:
            root = Path(temporary) / 'wire'
            with observe(root, api, 65536, 'http://127.0.0.1:0/v1', TOKEN) as proxy:
                result = httpx.post(proxy + '/chat/completions', content=BODY, headers=HEADERS,
                                    follow_redirects=False, trust_env=False)
                self.assertEqual(result.status_code, 307)
                self.assertEqual(result.headers['Location'], '/unexpected')
            self.assertEqual(calls, ['/v1/chat/completions'])

    def test_frozen_unobserved_session_endpoint_cannot_claim_observed_resume(self):
        import hermes_candidate as runner
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = root / 'old.report.json'
            parent = {'mode': 'resume', 'path': str(report)}
            with patch.object(runner, 'DIRECTORY', root):
                for endpoint in ('http://127.0.0.1:8093/v1', runner.OBSERVATION_URL):
                    ref = runner.write_receipt(root, 'profile', {'next_profile': {
                        'tools': {'tool_search': {'enabled': 'off'}}, 'model': {'base_url': endpoint}}})
                    report.write_text(json.dumps({'profile_lineage': ref}))
                    if endpoint == runner.OBSERVATION_URL:
                        runner.require_direct_tools_lineage(parent, runner.OBSERVATION_URL)
                    else:
                        with self.assertRaisesRegex(ValueError, '模型地址'):
                            runner.require_direct_tools_lineage(parent, runner.OBSERVATION_URL)


if __name__ == '__main__':
    unittest.main()
