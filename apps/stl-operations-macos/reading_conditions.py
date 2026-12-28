"""Small read-only observations for the Mac operator. No permission to start a task."""
import json
import os
import re
import stat
import time
from decimal import Decimal

from compilation_status import verify_directory


def sync_state(runtime, now):
    """Same freshness and state semantics as contexts.preflight. Return no file content."""
    try:
        folder = runtime / "private" / "stl-edge"
        for parent in (runtime, folder.parent, folder):
            verify_directory(parent)
        file = folder / "continuity-health.json"
        with os.fdopen(os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            meta = os.fstat(stream.fileno())
            if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()
                    or meta.st_mode & 0o077 or not 0 < meta.st_size <= 8192):
                return "unknown"
            raw = stream.read(8193)
            if len(raw) != meta.st_size or not os.path.samestat(meta, file.lstat()):
                return "unknown"
        data = json.loads(raw)
        checked = data.get("checked_at") if isinstance(data, dict) else None
        if type(checked) is not int or not 0 < checked <= now:
            return "unknown"
        if now - checked >= 360:
            return "stale"
        status = data.get("state")
        if status in ("current", "returned", "prepared"):
            return "fresh"
        return "failed" if status == "failed" else "unknown"
    except (OSError, ValueError, RecursionError):
        return "unknown"


def metrics(host):
    """Same physical-page estimate as operations_host.sample, plus the OS swap-out counter."""
    raw = host.command("/usr/bin/vm_stat").decode("ascii")
    size = int(re.search(r"page size of (\d+) bytes", raw)[1])
    counters = {k: int(n) for k, n in re.findall(r"^([^:\n]+):\s*(\d+)\.$", raw, re.M)}
    used = size * sum(counters[k] for k in
                      ("Pages wired down", "Anonymous pages", "Pages occupied by compressor"))
    capacity = int(host.sysctl("hw.memsize"))
    used_swap = re.search(r"\bused\s*=\s*(\d+(?:\.\d+)?)M\b", host.sysctl("vm.swapusage"))[1]
    written = size * counters["Swapouts"]
    stock = round(Decimal(used_swap) * 1048576)
    if (size not in (4096, 16384) or not 0 < used <= capacity < 2**63
            or max(written, stock) >= 2**63):
        raise ValueError("invalid memory counters")
    return dict(room=capacity-used, stock=stock, written=written)


def observe(runtime, host):
    # Failure to sample one signal must not conceal another, particularly pressure warnings.
    try:
        level = host.sysctl("kern.memorystatus_vm_pressure_level")
    except (OSError, ValueError):
        level = None
    try:
        data = metrics(host)
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError):
        data = None
    now = int(time.time())
    return dict(at=now, pressure={"1": "normal", "2": "warning", "4": "critical"}.get(level, "unknown"),
                memory=data, sync=sync_state(runtime, now))


def recent(report, now):
    """Reduce the existing protocol 21 ring in memory. Estimates are never a start signal."""
    history, system = report.get("history"), report.get("system")
    if (not isinstance(history, list) or not 2 <= len(history) <= 180
            or not isinstance(system, dict) or type(system.get("total")) is not int
            or not 0 < system["total"] <= 2**30):
        return None
    fields = ("at", "room", "swapouts", "pressure")
    previous = None
    for row in history:
        if (not isinstance(row, dict)
                or not all(type(row.get(field)) is int for field in fields)
                or not 0 < row["at"] <= now or not 0 <= row["room"] <= system["total"]
                or not 0 <= row["swapouts"] < 2**53 or row["pressure"] not in (1, 2, 4)):
            return None
        if previous is not None and (not 0 < row["at"] - previous["at"] <= 12
                                     or row["swapouts"] < previous["swapouts"]):
            return None
        previous = row
    if (now - previous["at"] > 10 or now - history[0]["at"] > 900
            or any(type(system.get(k)) is not int or system[k] != previous[k] for k in fields)):
        return None
    rooms = [row["room"] for row in history]
    # The scheduler rounds counters to MiB. Never claim byte accuracy or infer idle time.
    return dict(seconds=previous["at"] - history[0]["at"], samples=len(rooms),
                low=min(rooms), high=max(rooms), above=sum(v >= 7680 for v in rooms),
                warnings=sum(row["pressure"] != 1 for row in history),
                written=previous["swapouts"] - history[0]["swapouts"])


def activity(report, now):
    """Only counts. Do not expose or retain model identities, lanes or queued work."""
    source, engines = report.get("system"), report.get("status")
    queue, running = report.get("queue"), report.get("active")
    if (not isinstance(source, dict) or type(source.get("at")) is not int
            or not 0 <= now-source["at"] <= 10 or "active" not in report
            or not isinstance(engines, dict) or not isinstance(queue, list)
            or len(queue) > 48 or not all(isinstance(q, dict) for q in queue)
            or running is not None and not isinstance(running, dict)
            or any(not isinstance(engines.get(k), list) for k in ("mlx", "ollama"))
            or type(engines.get("mlxBusy")) is not bool):
        return None
    return dict(queued=len(queue), active=running is not None, mlxBusy=engines["mlxBusy"],
                loaded=len(engines["mlx"])+len(engines["ollama"]))


def summary(report, now):
    """Only describe the observed broker. This is never an admission decision."""
    if (not isinstance(report,dict) or report.get("protocol") != 21
            or type(report.get("time")) is not int or abs(now-report["time"]) > 10):
        return None
    mode = report.get("mode")
    policy = "auto" if mode == "auto" else "other"
    if mode == "library" and report.get("target") == "" and type(report.get("until")) is int:
        if 0 < report["until"] - report["time"] <= 720*60:
            policy = "library"
    if any(report.get(k) is not False for k in ("registryError","storageError","archiveUnknown")):
        policy = "unknown"
    result = dict(policy=policy)
    for key, fn in (("recent", recent), ("activity", activity)):
        part = fn(report, now)
        if part is not None:
            result[key] = part
    services = report.get("apps")
    if (not isinstance(services,dict) or type(services.get("at")) is not int
            or not 0 <= now-services["at"] < 60):
        return result
    wx = services.get("wx")
    if isinstance(wx,list) and len(wx) == 2 and all(type(v) is bool for v in wx):
        result["foreground"] = all(wx)
    if type(services.get("site")) is bool:
        result["site"] = services["site"]
    age = services.get("siteAge")
    if type(age) is int and 0 <= age and age + now - services["at"] < 420:
        for name in ("lan","public"):
            if type(services.get(name)) is bool:
                result[name] = services[name]
    return result


def waiting_status(report, now):
    """The foreground launcher may wait only in the existing, healthy auto mode.
    An empty queue here cannot authorize an inference or replace the live guard.
    """
    value = summary(report, now)
    if (not value or value.get("policy") != "auto" or value.get("site") is not True
            or value.get("foreground") is not True or not value.get("activity")
            or any(report.get(k) is not False for k in ("archiveBusy", "preparing", "trimPending"))
            or report.get("plans") != [] or report["system"].get("pressure") != 1
            or type(report["system"].get("pressure")) is not int):
        return "hold"
    return "busy" if any(value["activity"].values()) else "idle"


def broker(*, waiting=False):
    """One bounded status read. Never retain the raw report, job names, queue or events."""
    import socket
    from pathlib import Path
    channel = Path.home()/".local/share/winston-scheduler/queue.sock"
    try:
        verify_directory(channel.parent)
        meta = channel.lstat()
        if not stat.S_ISSOCK(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
            return None
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            deadline = time.monotonic()+1
            client.settimeout(1)
            client.connect(str(channel))
            client.sendall(b'{"op":"status"}\n')
            data = bytearray()
            while len(data)<=262144 and not data.endswith(b"\n"):
                client.settimeout(max(0,deadline-time.monotonic()))
                chunk = client.recv(8192)
                if not chunk:
                    return None
                data.extend(chunk)
            if len(data)<=262144 and os.path.samestat(meta,channel.lstat()):
                reduce = waiting_status if waiting else summary
                return reduce(json.loads(data),int(time.time()))
    except (OSError,ValueError,RecursionError):
        return None


def dashboard(runtime, host):
    return dict(observe(runtime,host),scheduler=broker())
