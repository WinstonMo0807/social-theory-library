"""Mac-only collector. Run as the login user with python -m catalog.services.operations_host."""

import argparse
import ctypes
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import subprocess
import tempfile
import time
from uuid import NAMESPACE_URL, uuid4, uuid5

INTERVAL = 60
RETENTION = 24 * 3600
SERVICES = {
    "native-lan.api": "书库 API",
    "native-lan.web": "书库网页",
    "native-lan.postgres": "数据库",
    "native-lan.redis": "任务队列",
    "native-lan.search": "全文检索",
    "native-lan.worker": "后台处理",
    "native-lan.index": "索引处理",
    "native-lan.ingestion": "文献入库",
    "native-lan.query": "查询处理",
    "native-lan.beat-lan": "定时调度",
    "native-lan.ocr": "文字识别",
    "native-lan.inference": "模型推理",
    "native-lan.preview": "文件预览",
    "native-lan.mcp": "书库 MCP",
    "native-lan.proxy": "书库代理",
    "mac-public-tunnel": "公网隧道",
    "public-candidate.api": "独立源站 API",
    "public-candidate.web": "独立源站网页",
    "public.mcp": "公网 MCP",
}


def state_path():
    return Path(
        os.environ.get("STL_OPERATIONS_STATE")
        or Path.home() / "Library/Application Support/STL/operations/state.json"
    )


def read_state(path=None):
    try:
        with (path or state_path()).open() as stream:
            state = json.load(stream)
        if not isinstance(state, dict) or state.get("version") != 1:
            return {}
        for key in ("samples", "services", "events"):
            if not isinstance(state.get(key), list) or not all(
                isinstance(row, dict) for row in state[key]
            ):
                return {}
        if any(
            not isinstance(p.get("at"), int)
            or not {"cpu", "gpu", "memory", "capacity"} <= p.keys()
            for p in state["samples"]
        ):
            return {}
        return state
    except (OSError, ValueError):
        return {}


def command(*args):
    try:
        proc = subprocess.run(args, capture_output=True, timeout=3, check=False)
        return proc.stdout if proc.returncode == 0 else b""
    except (OSError, subprocess.TimeoutExpired):
        return b""


def sysctl(name):
    return command("/usr/sbin/sysctl", "-n", name).decode().strip()


def cpu_ticks():
    # Darwin HOST_CPU_LOAD_INFO counts user, system, idle and nice ticks.
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    ticks = (ctypes.c_uint * 4)()
    count = ctypes.c_uint(4)
    port = lib.mach_host_self()
    try:
        if lib.host_statistics(port, 3, ticks, ctypes.byref(count)) == 0:
            return list(ticks)
    finally:
        lib.mach_port_deallocate(
            ctypes.c_uint.in_dll(lib, "mach_task_self_").value, port
        )
    return None


def gpu_percent():
    raw = command("/usr/sbin/ioreg", "-a", "-r", "-c", "IOAccelerator", "-d", "1")
    if raw:
        try:
            for device in plistlib.loads(raw):
                usage = device.get("PerformanceStatistics", {}).get(
                    "Device Utilization %"
                )
                if isinstance(usage, (int, float)) and 0 <= usage <= 100:
                    return usage
        except (ValueError, plistlib.InvalidFileException):
            pass
    return None


def processes():
    listing = command("/bin/launchctl", "list")
    rows = {}
    for line in listing.decode(errors="replace").splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[2].startswith("com.winston.stl."):
            rows[fields[2].removeprefix("com.winston.stl.")] = fields[0]
    services = []
    configured = dict(SERVICES)
    for name, label in {"pg":"数据库", "redis":"队列", "vector":"Qdrant", "reader":"文档解析", "api":"API", "web":"管理页", "model":"本机推理桥"}.items():
        key = "weknora." + name
        if key in rows:
            configured[key] = "WeKnora " + label
    for key, label in configured.items():
        pid = rows.get(key)
        # A launch agent missing from this bootstrap domain may never have been installed.
        status = (
            "running"
            if pid and pid.isdigit()
            else "stopped"
            if pid == "-"
            else "unknown"
        )
        services.append(
            {
                "key": key,
                "label": label,
                "status": status,
                "pid": int(pid) if status == "running" else None,
            }
        )
    pids = [str(row["pid"]) for row in services if row["pid"]]
    usage = {}
    if pids:
        for line in (
            command("/bin/ps", "-p", ",".join(pids), "-o", "pid=,%cpu=,rss=")
            .decode()
            .splitlines()
        ):
            fields = line.split()
            if len(fields) == 3:
                usage[int(fields[0])] = (float(fields[1]), int(fields[2]) * 1024)
    for row in services:
        row["cpu"], row["rss"] = usage.get(row["pid"], (None, None))
    return services


def disk_counters():
    raw = command(
        "/usr/sbin/ioreg", "-a", "-r", "-c", "IOBlockStorageDriver", "-d", "1"
    )
    counters = {}
    try:
        for device in plistlib.loads(raw):
            stats = device.get("Statistics", {})
            key = device.get("IORegistryEntryID")
            reads, writes = stats.get("Bytes (Read)"), stats.get("Bytes (Write)")
            if key is not None and type(reads) is int and type(writes) is int:
                counters[str(key)] = [reads, writes]
    except (ValueError, plistlib.InvalidFileException):
        pass
    return counters


def network_counters():
    # Link-level counters only. Exclude loopback and tunnels to avoid double counting.
    result = {}
    for line in command("/usr/sbin/netstat", "-ibn").decode(errors="replace").splitlines():
        cols = line.split()
        if len(cols) >= 10 and re.fullmatch(r"en[0-9]+", cols[0]) and cols[2].startswith("<Link#"):
            if cols[6].isdigit() and cols[9].isdigit():
                result[cols[0]] = [int(cols[6]), int(cols[9])]
    return result


def public_metrics(sample):
    fields = (
        "cpu",
        "gpu",
        "memory",
        "capacity",
        "swap",
        "pressure",
        "disk_free",
        "disk_total",
        "disk_read_bps",
        "disk_write_bps",
        "net_in_bps", "net_out_bps",
    )
    return {field: sample.get(field) for field in fields}


def sample(previous):
    at = int(time.time())
    ticks = cpu_ticks()
    old = previous.get("ticks")
    cpu = None
    if old and ticks and len(old) == len(ticks) and 0 < at - previous["at"] <= 180:
        delta = [a - b for a, b in zip(ticks, old)]
        if min(delta) >= 0 and sum(delta):
            cpu = round(100 * (1 - delta[2] / sum(delta)), 1)
    vm = command("/usr/bin/vm_stat").decode()
    size = re.search(r"page size of (\d+)", vm)
    pages = dict(
        (key, int(n)) for key, n in re.findall(r"^([^:\n]+):\s+(\d+)\.", vm, re.M)
    )
    # Approximation from resident wired, anonymous and compressed physical pages.
    keys = ["Pages wired down", "Anonymous pages", "Pages occupied by compressor"]
    used = (
        int(size[1]) * sum(pages[k] for k in keys)
        if size and all(k in pages for k in keys)
        else None
    )
    swap = re.search(r"used\s*=\s*([\d.]+)([KMGT])", sysctl("vm.swapusage"))
    memory = sysctl("hw.memsize")
    disk = shutil.disk_usage("/")
    io = disk_counters()
    old_io = previous.get("io", {})
    rates = [None, None]
    seconds = at - previous.get("at", at)
    if io and io.keys() == old_io.keys() and 0 < seconds <= 180:
        for i in range(2):
            deltas = [values[i] - old_io[key][i] for key, values in io.items()]
            if min(deltas) >= 0:
                rates[i] = round(sum(deltas) / seconds)
    network = network_counters()
    old_net = previous.get("network", {})
    net_rates = [None, None]
    if network and network.keys() == old_net.keys() and 0 < seconds <= 180:
        for i in range(2):
            changes = [v[i] - old_net[k][i] for k, v in network.items()]
            if min(changes) >= 0:
                net_rates[i] = round(sum(changes) / seconds)
    return {
        "network": network,
        "net_in_bps": net_rates[0],
        "net_out_bps": net_rates[1],
        "at": at,
        "ticks": ticks,
        "cpu": cpu,
        "gpu": gpu_percent(),
        "memory": used,
        "capacity": int(memory) if memory.isdigit() else None,
        "pressure": {"1": "normal", "2": "warning", "4": "critical"}.get(
            sysctl("kern.memorystatus_vm_pressure_level"), "unknown"
        ),
        "swap": round(float(swap[1]) * 1024 ** ("KMGT".index(swap[2]) + 1))
        if swap
        else None,
        "disk_free": disk.free,
        "disk_total": disk.total,
        "io": io,
        "disk_read_bps": rates[0],
        "disk_write_bps": rates[1],
    }


def track_events(state, point, services):
    at = point["at"]
    events = state.setdefault("events", [])
    pending = state.setdefault("pending", {})
    conditions = {
        s["key"]: ({"running": False, "stopped": True}.get(s["status"]), s["label"])
        for s in services
    }
    conditions["memory"] = (
        {"critical": True, "normal": False, "warning": False}.get(point["pressure"]),
        "Mac 内存压力",
    )
    active = {e["key"]: e for e in events if e["end"] is None}
    for key, (bad, label) in conditions.items():
        if bad is None:
            pending.pop(key, None)
            continue
        if not bad:
            pending.pop(key, None)
            if key in active:
                active[key]["end"] = at
            continue
        if key in active:
            active[key]["last"] = at
            continue
        start = pending.setdefault(key, at)
        if at - start >= INTERVAL:
            events.append(
                {
                    "id": str(uuid4()),
                    "key": key,
                    "label": label,
                    "start": start,
                    "last": at,
                    "end": None,
                }
            )
    state["events"] = [
        event
        for event in events
        if event["end"] is None or at - event["end"] <= RETENTION
    ]


def collector_gap(state, now):
    samples = state.get("samples", [])
    if not samples or now - samples[-1]["at"] <= INTERVAL * 2:
        return None
    start = samples[-1]["at"] + INTERVAL * 2
    return {
        "id": str(uuid5(NAMESPACE_URL, f"stl-operations:collector:{start}")),
        "key": "collector",
        "label": "Mac 资源采集",
        "start": start,
        "last": now,
        "end": None,
    }


def host_events(state, now):
    gap = collector_gap(state, now)
    return state.get("events", []) + ([gap] if gap else [])


def collect(path):
    import fcntl

    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = read_state(path)
        samples = state.get("samples", [])
        previous = samples[-1] if samples else {}
        if previous and 0 <= time.time() - previous["at"] < INTERVAL - 1:
            return
        point = sample(previous)
        services = processes()
        gap = collector_gap(state, point["at"])
        if gap:
            state["pending"] = {}
            state.setdefault("events", []).append({**gap, "end": point["at"]})
        state.update(
            version=1,
            services=services,
            samples=[p for p in samples if 0 < point["at"] - p["at"] < RETENTION]
            + [point],
        )
        track_events(state, point, services)
        with tempfile.NamedTemporaryFile(
            mode="w", dir=path.parent, delete=False
        ) as tmp:
            try:
                json.dump(state, tmp, ensure_ascii=False, separators=(",", ":"))
                tmp.flush()
                os.replace(tmp.name, path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="记录这台 Mac 的资源和书库进程。")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if platform.system() != "Darwin":
        parser.error("请在运行书库的 Mac 上启动采集。")
    while True:
        collect(state_path())
        if args.once:
            return
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
