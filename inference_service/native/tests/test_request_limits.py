"""Long generation has a separate bound; heartbeats still enforce cancellation."""
from contextlib import nullcontext
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import socket
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

import httpx
import uvicorn

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from admission import Admission, Resources, GIB
from native_runtime import NativeRuntime
from runtime import InferenceError


class RequestLimitsTest(unittest.TestCase):
    def test_only_explicit_background_generation_gets_long_deadline(self):
        runtime=NativeRuntime('unused')
        runtime.require=Mock()
        runtime.models={'generation':{'backend_id':'model','context_capacity':65536}}
        runtime.post=Mock(return_value={'count':63016,'max_model_len':65536})
        payload={'messages':[{'role':'user','content':'fixture'}],'max_tokens':32}
        with patch('native_runtime.time.monotonic',return_value=100):
            self.assertEqual(runtime.prepare_chat(payload)[1],220)
            with runtime.work_class(True):
                self.assertEqual(runtime.prepare_chat(payload)[1],700)
            self.assertEqual(runtime.prepare_chat(payload)[1],220)
        self.assertTrue(all(call.args[2]==220 for call in runtime.post.call_args_list))

    def test_heartbeat_cancels_and_closes_upstream_on_pressure_or_disconnect(self):
        for cause in ('pressure','disconnect','deadline'):
            with self.subTest(cause=cause):
                pressure=[1];canceled=[False];closed=[]
                runtime=NativeRuntime('unused')
                runtime.base='http://127.0.0.1:1'
                runtime.verify_backend=Mock()
                runtime.admission=Admission(lambda:Resources(24*GIB,8*GIB,pressure[0],0,GIB),baseline_bytes=10*GIB)
                now=[time.monotonic()];deadline=now[0]+10
                class Heartbeats(httpx.SyncByteStream):
                    def __iter__(self):
                        yield b' '
                        if cause=='pressure':pressure[0]=2;now[0]+=2
                        if cause=='disconnect':canceled[0]=True
                        if cause=='deadline':now[0]=deadline+1
                        yield b' '
                        raise AssertionError('canceled stream must not continue')
                    def close(self):closed.append(True)
                client=httpx.Client(transport=httpx.MockTransport(lambda request:httpx.Response(200,stream=Heartbeats())))
                with patch('native_runtime.httpx.Client',return_value=client),patch('native_runtime.time.monotonic',side_effect=lambda:now[0]),runtime.work_class(True,lambda:canceled[0]):
                    with self.assertRaises(InferenceError) as caught:
                        runtime.post('/v1/chat/completions',{},deadline)
                self.assertEqual(caught.exception.code,{'pressure':'resource_pressure','disconnect':'inference_canceled','deadline':'inference_timeout'}[cause])
                self.assertTrue(closed)
                self.assertFalse(runtime.admission.running)

    def test_silent_http_timeout_keeps_timeout_code(self):
        runtime=NativeRuntime('unused');runtime.verify_backend=Mock()
        runtime.admission=Admission(lambda:Resources(24*GIB,8*GIB,1,0,GIB),baseline_bytes=10*GIB)
        runtime.dispatch=lambda deadline:nullcontext()
        def timed_out(request):raise httpx.ReadTimeout('fixture',request=request)
        client=httpx.Client(transport=httpx.MockTransport(timed_out))
        with patch('native_runtime.httpx.Client',return_value=client):
            with self.assertRaises(InferenceError) as caught:
                runtime.post('/v1/chat/completions',{},time.monotonic()+600)
        self.assertEqual((caught.exception.code,caught.exception.status),('inference_timeout',504))

    def test_real_http_disconnect_releases_upstream_and_slot(self):
        import app
        for streaming in (False,True):
            with self.subTest(streaming=streaming):
                started=threading.Event();closed=threading.Event()
                class Backend(BaseHTTPRequestHandler):
                    protocol_version='HTTP/1.1'
                    def log_message(self,*args):pass
                    def do_POST(self):
                        payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                        self.send_response(200);self.send_header('Transfer-Encoding','chunked');self.end_headers()
                        self.close_connection=True;started.set()
                        if payload['messages'][0]['content']=='complete':
                            value=b'data: {"choices":[]}\n\ndata: [DONE]\n\n' if payload.get('stream') else json.dumps({'choices':[{'finish_reason':'stop','message':{'content':'OK'}}],'usage':{'prompt_tokens':10}}).encode()
                            self.wfile.write(f'{len(value):x}\r\n'.encode()+value+b'\r\n0\r\n\r\n');self.wfile.flush()
                            return
                        chunk=b'data: {"choices":[]}\n\n' if payload.get('stream') else b' '
                        try:
                            for _ in range(80):
                                self.wfile.write(f'{len(chunk):x}\r\n'.encode()+chunk+b'\r\n')
                                self.wfile.flush();time.sleep(.05)
                        except (BrokenPipeError,ConnectionResetError):closed.set()
                backend=ThreadingHTTPServer(('127.0.0.1',0),Backend)
                threading.Thread(target=backend.serve_forever,daemon=True).start()
                runtime=NativeRuntime('unused');runtime.prepare=Mock();runtime.verify_backend=Mock()
                runtime.identity=Mock(return_value={});runtime.headers={}
                runtime.base=f'http://127.0.0.1:{backend.server_port}'
                runtime.prepare_chat=lambda payload:(payload,time.monotonic()+3)
                runtime.admission=Admission(lambda:Resources(24*GIB,8*GIB,1,0,GIB),baseline_bytes=10*GIB)
                sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
                server=uvicorn.Server(uvicorn.Config(app.app,log_level='error',access_log=False))
                thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True)
                with patch.object(app,'native',runtime),patch.object(app.runtime,'prepare'),patch.dict(os.environ,{'STL_NATIVE_API_KEY':'local-test-key'}):
                    thread.start()
                    try:
                        for _ in range(100):
                            if server.started:break
                            time.sleep(.01)
                        url=f'http://127.0.0.1:{port}/v1/chat/completions'
                        payload={'messages':[{'role':'user','content':'fixture'}],'stream':streaming}
                        with httpx.Client(trust_env=False,timeout=.5) as client:
                            self.assertEqual(client.post(url,json=payload).status_code,401)
                            headers={'Authorization':'Bearer local-test-key'}
                            completed=client.post(url,json={**payload,'messages':[{'role':'user','content':'complete'}]},headers=headers)
                            self.assertEqual(completed.status_code,200)
                            if streaming:self.assertIn('[DONE]',completed.text)
                            else:self.assertEqual(completed.json()['choices'][0]['message']['content'],'OK')
                            started.clear();closed.clear()
                            if streaming:
                                with client.stream('POST',url,json=payload,headers=headers) as response:
                                    self.assertEqual(response.status_code,200)
                                    chunks=response.iter_bytes()
                                    next(chunks);next(chunks)
                            else:
                                with self.assertRaises(httpx.ReadTimeout):client.post(url,json=payload,headers=headers)
                        self.assertTrue(started.is_set())
                        self.assertTrue(closed.wait(1.5),'client disconnect must close its upstream')
                        with runtime.admission.condition:
                            self.assertTrue(runtime.admission.condition.wait_for(lambda:not runtime.admission.running,timeout=1.5))
                    finally:
                        server.should_exit=True;thread.join(5)
                        backend.shutdown();backend.server_close();sock.close()


if __name__=='__main__':unittest.main()
