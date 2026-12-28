"""Bounded control over this Mac's private Standard deployment. No arbitrary commands."""
from contextlib import contextmanager
import fcntl
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import subprocess
import time
from uuid import UUID

ROOT = Path.home()/".local/share/stl/weknora-standard"
PREFIX = "com.winston.stl.weknora."
PORTS = {"pg":59441, "redis":59442, "vector":59444, "model":59447, "reader":59448, "api":59445, "web":59446}
DOMAIN = f"gui/{os.getuid()}"


def private(path):
    return not path.is_symlink() and path.stat().st_uid == os.getuid() and not path.stat().st_mode & 0o022


def launch(*args):
    return subprocess.run(["/bin/launchctl",*args],stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,timeout=3,check=False)


def jobs():
    result=launch("list")
    if result.returncode:
        raise OSError("launchctl")
    mapping={}
    for line in result.stdout.decode(errors="replace").splitlines():
        fields=line.split()
        if len(fields)==3 and fields[2].startswith(PREFIX):
            mapping[fields[2][len(PREFIX):]]=int(fields[0]) if fields[0].isdigit() else None
    return mapping


def probe(name):
    try:
        if name in ("web","api"):
            conn=HTTPConnection("127.0.0.1",PORTS[name],timeout=.4)
            try:
                conn.request("GET","/health" if name=="api" else "/")
                r=conn.getresponse()
                data=r.read(16384)
                return r.status==200 and (b"ok" in data if name=="api" else b'id="app"' in data)
            finally:
                conn.close()
        with socket.create_connection(("127.0.0.1",PORTS[name]),timeout=.3):
            return True
    except (OSError,ValueError):
        return False


def snapshot(action="status"):
    running=jobs()
    pids=[str(running[k]) for k in PORTS if running.get(k)]
    stats={}
    if pids:
        rows=subprocess.run(["/bin/ps","-o","pid=,%cpu=,rss=","-p",",".join(pids)],
                            capture_output=True,text=True,timeout=2).stdout
        for line in rows.splitlines():
            pid,cpu,rss=line.split()
            stats[int(pid)]=(float(cpu),int(rss)*1024)
    services=[]
    for name in PORTS:
        pid=running.get(name)
        cpu,rss=stats.get(pid,(None,None))
        state="stopped" if name not in running else "ready" if pid and probe(name) else "failed"
        if pid and action == "stop":
            state = "stopping"
        elif pid and action == "start" and state == "failed":
            state = "starting"
        services.append(dict(name=name,state=state,rss=rss,cpu=cpu))
    calls=failed=tokens=unknown=0
    usage=ROOT/"usage.jsonl"
    if usage.is_file():
        with usage.open("rb") as stream:
            if usage.stat().st_size>2_000_000:
                stream.seek(-2_000_000,2)
                stream.readline()
            for raw in stream:
                try:
                    entry=json.loads(raw)
                except ValueError:
                    continue
                calls+=1
                failed+=int(not entry["ok"])
                tokens+=entry["tokens"] or 0
                unknown+=int(entry["tokens"] is None)
    links={}
    for name in ("kb","wiki"):
        path=ROOT/(name+".json")
        if path.is_file() and private(path):
            links[name]=str(UUID(json.loads(path.read_text())["kb"]))
    return dict(links=links,services=services,ready=all(s["state"]=="ready" for s in services),
                calls=calls,failed=failed,tokens=tokens,unknown=unknown,at=int(time.time()))


@contextmanager
def exclusive_operation():
    """Keep a pilot session and its cleanup under a single ownership lock."""
    if not private(ROOT) or not private(ROOT/"agents"):
        raise ValueError
    with (ROOT/"actions.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield _recorded


def _recorded(action,guard=None):
    if action not in ("status","start","stop"):
        raise ValueError
    try:
        report = operate(action,guard)
    except Exception as exc:
        record({"action":action, "error":type(exc).__name__, "at":int(time.time())})
        raise
    record(dict(action=action, **report))
    return report


def control(action):
    try:
        with exclusive_operation() as run:
            return run(action)
    except BlockingIOError:
        if action=="status":
            report = snapshot()
            if report.get("services") and history_ready(report):
                report["supervisedHistory"] = True
            return report
        raise RuntimeError("隔离任务正在使用服务，当前不能切换运行状态。")


def operate(action,guard=None):
    if action=="start":
        level=subprocess.check_output(["/usr/sbin/sysctl","-n","kern.memorystatus_vm_pressure_level"],timeout=2).strip()
        if level not in (b"1",b"2"):
            raise RuntimeError("当前内存状态不允许启动，请稍后再试。")
        for name in PORTS:
            if guard:
                guard()
            path=ROOT/"agents"/(name+".plist")
            if not private(path):
                raise ValueError
            table=jobs()
            if name in table and not table[name]:
                if launch("bootout",DOMAIN+"/"+PREFIX+name).returncode:
                    raise OSError
            if not table.get(name):
                if probe(name) or launch("bootstrap",DOMAIN,str(path)).returncode:
                    raise OSError
            if name=="reader":
                # The standalone parser starts slowly. Status stays unavailable until it listens.
                continue
            for _ in range(65 if name=="api" else 22):
                if guard:
                    guard()
                if probe(name):
                    break
                time.sleep(.1)
            else:
                break
    elif action=="stop":
        for name in reversed(PORTS):
            if name in jobs() and launch("bootout",DOMAIN+"/"+PREFIX+name).returncode:
                raise OSError
        for _ in range(30):
            if not set(jobs()).intersection(PORTS):
                break
            time.sleep(.1)
    return snapshot(action)


# Only for bounded, supervised history reads. The interactive console still needs all services.
HISTORY_JOBS = ("pg", "redis", "api", "web")


def history_ready(report):
    rows = report["services"]
    return (report["ready"] is False and len(rows)==len(PORTS)
            and {row["name"]:row["state"] for row in rows} ==
            {k:("ready" if k in HISTORY_JOBS else "stopped") for k in PORTS})


@contextmanager
def history_only(guard, validate, sample):
    """Never adopt or stop another operation's jobs. No interactive start action uses this mode."""
    with exclusive_operation():
        guard()
        validate()
        if set(jobs()).intersection(PORTS) or any(probe(k) for k in PORTS):
            raise RuntimeError("已有服务正在运行，暂不启动核史。")
        started = {}
        try:
            for name in HISTORY_JOBS:
                guard()
                path = ROOT/"agents"/(name+".plist")
                if not private(path) or name in jobs() or probe(name):
                    raise RuntimeError("服务启动条件已变动。")
                if launch("bootstrap",DOMAIN,str(path)).returncode:
                    raise OSError("启动失败")
                started[name] = None
                for _ in range(180 if name=="api" else 40):
                    guard()
                    pid = jobs().get(name)
                    if pid:
                        if started[name] not in (None,pid):
                            raise RuntimeError("进程已变化。")
                        started[name] = pid
                        if probe(name):
                            break
                    time.sleep(.1)
                else:
                    raise RuntimeError("核史服务未就绪。")

            def observe(phase):
                guard()
                if (not history_ready(snapshot()) or any(jobs().get(k)!=pid for k,pid in started.items())
                        or any(probe(k) for k in PORTS if k not in HISTORY_JOBS)):
                    raise RuntimeError("核史期间服务状态已变化。")
                sample(phase)

            observe("ready")
            record(dict(action="history",phase="started",at=int(time.time())))
            yield observe
            observe("verified")
        except BaseException as exc:
            record(dict(action="history",phase="interrupted",error=type(exc).__name__,at=int(time.time())))
            raise
        finally:
            failed = []
            for name in reversed(started):
                try:
                    table = jobs()
                    if name not in table:
                        continue
                    if (started[name] and table[name] not in (None,started[name])) or launch(
                            "bootout",DOMAIN+"/"+PREFIX+name).returncode:
                        failed.append(name)
                except (OSError,subprocess.TimeoutExpired):
                    failed.append(name)
            for _ in range(50):
                if not set(jobs()).intersection(started) and not any(probe(k) for k in started):
                    break
                time.sleep(.1)
            else:
                failed.append("still_running")
            record(dict(action="history",phase="shutdown",failed=failed,at=int(time.time())))
            if failed:
                raise RuntimeError("核史后仍有服务需要检查。")
        validate()


def record(event):
    history = ROOT / "operations.jsonl"
    if history.exists() and history.stat().st_size >= 4_000_000:
        # Retain previous histories as well as the original operations.previous file.
        history.rename(ROOT / f"operations.{time.time_ns()}.jsonl")
    with history.open("a") as out:
        print(json.dumps(event), file=out)
