"""Build an unoptimized, private test bundle. Never install or launch it."""
import hashlib
import os
from pathlib import Path
import plistlib
import signal
import subprocess
import sys
from tempfile import mkdtemp
from time import monotonic,sleep

from books.verify_annotated_queue import Foreground
from contexts import preflight,session
from contexts.batch_guard import BatchGuard

APP=Path(__file__).resolve().parents[3]/"apps/stl-operations-macos"


def sample(pid):
    lines=subprocess.check_output(["/bin/ps","-axo","pgid=,rss=,comm="],text=True,timeout=2)
    members=[line.split(maxsplit=2) for line in lines.splitlines() if line.strip()]
    group=[(int(rss),Path(exe).name) for pg,rss,exe in members if int(pg)==pid]
    return sum(rss for rss,_ in group),sum(exe=="swift-frontend" for _,exe in group)


def build(folder):
    from reading_conditions import broker
    from d2_voice_cycle import resident
    from resource_cycle import inactive
    p=Foreground()
    app=folder/"STL-Review.app"
    stage="serial-review"
    start=monotonic()
    peak=workers=samples=0
    with BatchGuard(folder,stage,read=p.read) as guard:
        def check():
            guard.check()
            if p.room<5120 or p.writes[-1][1]!=p.start_writes or broker(waiting=True)!="idle":
                raise InterruptedError("reservation")
        check()
        if not inactive() or resident(guard.check):
            raise InterruptedError("not_idle")
        check()
        with (folder/"build.log").open("xb") as log:
            proc=subprocess.Popen([sys.executable,str(APP/"build.py"),str(app),"--serial-review"],
                                  stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
            try:
                while proc.poll() is None:
                    check()
                    rss,count=sample(proc.pid)
                    samples+=1
                    peak=max(peak,rss)
                    workers=max(workers,count)
                    if count>1 or rss>=1024*1024:
                        raise InterruptedError("process_budget")
                    sleep(.3)
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid,signal.SIGTERM)
                    proc.wait(timeout=10)
                print("measured",samples,"group_peak_kib",peak,"compilers",workers,
                      "seconds",round(monotonic()-start,2),flush=True)
        if proc.returncode:
            raise SystemExit(proc.returncode)
        check()
        assert plistlib.loads((app/"Contents/Info.plist").read_bytes())["STLSerialReview"] is True
        subprocess.run(["codesign","--verify","--strict",str(app)],check=True)
        digest=hashlib.sha256((app/"Contents/MacOS/STLOperations").read_bytes()).hexdigest()
        check()
    print("verified",digest,flush=True)


if __name__=="__main__":
    os.umask(0o077)
    sys.path.append(str(APP))
    preflight.main(False)
    folder=Path(mkdtemp(dir=session.BASE,prefix="revisit-build-"))
    print(folder.name,flush=True)
    try:
        build(folder)
    except InterruptedError as exc:
        session.desk.append(folder,"serial-review.jsonl",dict(held=True,cause=str(exc)))
        print("held",str(exc))
        raise SystemExit(42)
