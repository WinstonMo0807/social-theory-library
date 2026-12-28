"""Single local A / B / A idle cycle. Use only with already provisioned, stopped pilot services."""
import json
from pathlib import Path
import socket
import sys
import time

from library_audit import check_pressure

app = Path(__file__).resolve().parents[2] / "apps/stl-operations-macos"
sys.path.insert(0, str(app))
sys.path.insert(0, str(app / "api/catalog/services"))
import operations_host as host
import weknora_control as wk


def inactive():
    if set(wk.jobs()).intersection(wk.PORTS):
        return False
    for port in [*wk.PORTS.values(), 59443]:
        with socket.socket() as conn:
            conn.settimeout(.3)
            if conn.connect_ex(("127.0.0.1",port)) == 0:
                return False
    return True


def sample(label, count):
    prior = {}
    for _ in range(count):
        check_pressure()
        state = wk.snapshot()
        if label == "B":
            if not state["ready"]:
                raise RuntimeError("partial startup")
        elif not inactive():
            raise RuntimeError("unexpected candidate job")
        current = host.sample(prior)
        prior = current
        print(json.dumps(dict(phase=label, timestamp=int(time.time()),
            metrics=host.public_metrics(current), services=state["services"],
            calls=state["calls"], failures=state["failed"])), flush=True)
        time.sleep(2)


def cycle():
    if not inactive():
        raise RuntimeError("preserve existing services")
    sample("A_before", 6)
    check_pressure()
    if not inactive():
        raise RuntimeError("state changed before trial")
    try:
        state = wk.control("start")
        for _ in range(35):
            check_pressure()
            if state["ready"]:
                break
            time.sleep(1)
            state = wk.snapshot()
        sample("B", 6)
    finally:
        wk.control("stop")
        for _ in range(30):
            if inactive():
                break
            time.sleep(1)
        if not inactive():
            raise RuntimeError("shutdown pending")
    sample("A_after", 6)


if __name__ == "__main__":
    try:
        cycle()
    except InterruptedError:
        print(json.dumps({"stopped":"pressure", "timestamp":int(time.time())}), flush=True)
        raise SystemExit(42)
