#!/bin/sh
# Local check only. A private broker has no TCP listener. D1 replies are simulated.
set -eu
umask 077
cd "$(dirname "$0")/../../../api"
PROJ=$(dirname "$PWD")
: "${PY:?set PY to the project python}"
command -v redis-server >/dev/null
qroot=$(mktemp -d /tmp/stl-q.XXXXXXXX)

env -i PATH="$PATH" HOME="$HOME" PYTHONDONTWRITEBYTECODE=1 DATABASE_URL='sqlite:///:memory:' CELERY_TASK_ALWAYS_EAGER=false CACHE_URL='' CELERY_BROKER_URL="redis+socket://$qroot/redis.sock?virtual_host=0" CELERY_RESULT_BACKEND='cache+memory://' PYTHONPATH="$PROJ/deploy/macos:$PROJ/api" DJANGO_SETTINGS_MODULE=public_scheduler_settings R2_STAGING_TASK_QUEUE=r2_staging STL_CONTINUITY_SYNC_FILE="$qroot/sync.json" STL_EDGE_STATE="$qroot" "$PY" -B - <<'PY'
import django,os,sys,pathlib,subprocess as sp,time,json,secrets,base64,shutil
from contextlib import contextmanager
root=pathlib.Path(os.environ['STL_EDGE_STATE'])
assert root.parent==pathlib.Path('/tmp') and root.name.startswith('stl-q.')
@contextmanager
def run(*args):
    proc=sp.Popen(args,stdout=sp.DEVNULL,stderr=sp.DEVNULL,cwd=root)
    try:yield proc
    finally:
        proc.terminate()
        try:proc.wait(timeout=12)
        except sp.TimeoutExpired:proc.kill();proc.wait()
def wait(proc,fn):
    for _ in range(180):
        if fn(): return
        assert proc.poll() is None
        time.sleep(.1)
    raise TimeoutError()
django.setup()
from config.celery import app
from celery.beat import Scheduler
from django.db import connection
assert not app.conf.task_always_eager
assert app.conf.broker_url.startswith("redis+socket:///tmp/stl-q.")
p=root/"sync.json";p.touch(mode=0o600)
p.write_text(json.dumps(dict(target=str(connection.settings_dict["NAME"]),writer="managed",actors=[],assets=[],
    account_id="0"*32,database_id="11111111-1111-1111-1111-111111111111",token=secrets.token_hex(),release="build",
    record_key=base64.b64encode(secrets.token_bytes(32)).decode())))
child="""
import httpx, json, django
django.setup()
from config.celery import app
from unittest.mock import patch
def paused(request):
    assert request.url.host=="api.cloudflare.com"
    assert json.loads(request.content)["sql"].startswith("SELECT mode")
    return httpx.Response(200,json={"success":True,"result":[{"success":True,"results":[{"mode":"paused"}]}]})
client=httpx.Client
with patch.object(httpx,"Client",lambda **kw:client(**{**kw,"transport":httpx.MockTransport(paused)})):
    app.worker_main(["worker","--loglevel=ERROR","-P","solo","-c","1","--without-gossip","--without-mingle","--without-heartbeat","--queues","r2_staging","--hostname","offline-isolated@%h"])
"""
try:
    with run("redis-server","--port","0","--unixsocket",str(root/"redis.sock"),"--unixsocketperm","700","--dir",str(root),"--save","", "--appendonly","no") as redis:
        wait(redis,lambda:(root/"redis.sock").exists())
        scheduler=Scheduler(app=app)
        job=scheduler.schedule["recover-continuity"]
        assert job.task=="distribution.tasks.recover_continuity" and job.options["queue"]=="r2_staging"
        assert job.schedule.run_every.total_seconds()==120 and job.options["expires"]==110
        for i in range(2):
            receipt=root/"continuity-health.json"
            receipt.unlink(missing_ok=True)
            scheduler.apply_async(job)
            with run(sys.executable,"-B","-c",child) as worker:
                wait(worker,receipt.exists)
                assert json.loads(receipt.read_text())["state"]=="paused"
                print("Separate worker",i+1,"consumed pending job and confirmed pause",flush=True)
finally:
    shutil.rmtree(root)
PY
