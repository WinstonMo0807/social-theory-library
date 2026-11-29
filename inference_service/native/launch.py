"""Explicit candidate-only start. Never installs a LaunchAgent or touches Hermes.

Requires a measured non-AI baseline, verified model manifest and separate keys.
The caller must authorize P6 runtime use before invoking this script.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from native_manifest import load_manifest


def launch(root,baseline_bytes):
    manifest=load_manifest(root/'manifest.json')
    if not manifest['runtime'].get('generation_grammar'):
        raise ValueError('record the generation grammar runtime in a new manifest before launch')
    physical=int(subprocess.check_output(['/usr/sbin/sysctl','-n','hw.memsize']))
    budget=min(10*1024**3,physical-baseline_bytes-4*1024**3)
    if baseline_bytes<=0 or budget<=0:
        raise ValueError('a measured stable system baseline is required')
    import secrets
    os.environ.setdefault('STL_OMLX_API_KEY',secrets.token_urlsafe(32))
    for name in ('STL_NATIVE_API_KEY','STL_OMLX_API_KEY'):
        if len(os.environ.get(name,''))<32:
            raise ValueError(f'{name} must be supplied securely (at least 32 characters)')
    guard=(root/'gateway.lock').open('a')
    fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
    state=root/'omlx-state';state.mkdir(exist_ok=True)
    generation=manifest['models']['generation']
    settings={'version':1,'models':{
        generation['backend_id']:{'model_type_override':'llm','max_context_window':65536,
            'max_tokens':1024,'max_tool_result_tokens':65536,'is_pinned':False,
            'chat_template_kwargs':{'enable_thinking':False},'ttl_seconds':60},
        manifest['models']['embedding']['backend_id']:{'model_type_override':'embedding','is_pinned':False,'ttl_seconds':60},
        manifest['models']['reranker']['backend_id']:{'model_type_override':'reranker','is_pinned':False,'ttl_seconds':60}}}
    (state/'model_settings.json').write_text(json.dumps(settings,indent=2)+'\n')
    env={**os.environ,'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1',
        'OMLX_API_KEY':os.environ['STL_OMLX_API_KEY'],'STL_SYSTEM_BASELINE_BYTES':str(baseline_bytes),
        'STL_NATIVE_MANIFEST':str(root/'manifest.json'),'STL_OMLX_PID_FILE':str(root/'omlx.pid'),
        'STL_OMLX_URL':'http://127.0.0.1:8092','OMLX_HEADLESS':'1','STL_OMLX_CANDIDATE_ROOT':str(root)}
    omlx=[str(root/'venv/bin/python'),str(Path(__file__).with_name('omlx_entry.py')),'serve','--base-path',str(state),'--model-dir',str(root/'models'),
        '--host','127.0.0.1','--port','8092','--memory-guard-gb',str(budget/1024**3),
        '--max-concurrent-requests','1','--embedding-batch-size','8','--no-hf-cache','--no-cache','--headless']
    children=[]
    try:
        with (root/'omlx.log').open('a') as out:
            backend=subprocess.Popen(omlx,env=env,stdout=out,stderr=subprocess.STDOUT)
        children.append(backend);(root/'omlx.pid').write_text(str(backend.pid))
        with (root/'gateway.log').open('a') as out:
            gateway=subprocess.Popen([str(root/'venv/bin/python'),'-m','uvicorn','app:app','--host','127.0.0.1',
                '--port','8093','--workers','1','--no-access-log'],cwd=Path(__file__).resolve().parents[1],
                env=env,stdout=out,stderr=subprocess.STDOUT)
        children.append(gateway)
        def stop(*_): raise KeyboardInterrupt
        signal.signal(signal.SIGTERM,stop)
        while all(p.poll() is None for p in children): time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for child in children:
            if child.poll() is None: child.terminate()
        for child in children:
            try: child.wait(timeout=20)
            except subprocess.TimeoutExpired: child.kill();child.wait()
        (root/'omlx.pid').unlink(missing_ok=True)
        guard.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--system-baseline-bytes',type=int,required=True)
    args=parser.parse_args()
    launch(args.root.resolve(),args.system_baseline_bytes)
