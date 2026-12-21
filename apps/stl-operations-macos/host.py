"""Local Mac readings for the native application. No listener or remote calls."""
import json
import sys
import time
from pathlib import Path
from operations_host import INTERVAL, collect, host_events, public_metrics, read_state, state_path


def host_data(state, now, hours):
    samples = state.get("samples", [])
    last = samples[-1] if samples else None
    fresh = bool(last and 0 <= now - last["at"] <= 2 * INTERVAL)
    samples = [p for p in samples if 0 <= now - p["at"] <= hours * 3600]
    stride = max(1, (len(samples) + 149) // 150)
    points = samples[::stride]
    if samples and points[-1] is not samples[-1]:
        points.append(samples[-1])
    for prev, following in zip(samples, samples[1:]):
        if following["at"] - prev["at"] > 2 * INTERVAL:
            points.append(
                {
                    "at": prev["at"] + INTERVAL,
                    "cpu": None,
                    "gpu": None,
                    "memory": None,
                    "capacity": None,
                }
            )
    points.sort(key=lambda p: p["at"])
    return {
        "fresh": fresh,
        "at": last["at"] if last else None,
        "metrics": public_metrics(last) if last else None,
        "history": [
            {
                "at": p["at"],
                "cpu": p["cpu"],
                "gpu": p["gpu"],
                "memory": p["memory"],
                "capacity": p["capacity"],
            }
            for p in points
        ],
        "gap_seconds": stride * INTERVAL + 90,
        "processes": state.get("services", []) if fresh else [],
    }


if __name__ == "__main__":
    hours = int(sys.argv[1])
    if hours not in {1, 6, 24}:
        sys.exit(2)
    path = state_path()
    collect(path)
    state = read_state(path)
    now = time.time()
    result = host_data(state, now, hours)
    result["events"] = host_events(state, int(now))
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
