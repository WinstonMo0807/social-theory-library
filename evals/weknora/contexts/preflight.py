"""One local admission check. Never start a model, change a lease, or retry a paused job."""
import argparse
import json
import os
from pathlib import Path
import time

from contexts.session import BASE, Probe, desk


def synchronized(path, now):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 8192:
        return False
    data = json.loads(path.read_bytes())
    if not isinstance(data,dict):
        return False
    at = data.get("checked_at")
    return (type(at) is int and 0 <= now-at < 360
            and data.get("state") in ("current","prepared","returned"))


def continuity():
    path=Path(os.environ["NAT"])/"private/stl-edge/continuity-health.json"
    return synchronized(path,int(time.time()))


def reserve(probe, pause, healthy, idle, *, heavy, wait=time.sleep, watch=lambda:None):
    def check():
        watch()
        if probe.read()!=1:
            raise InterruptedError(probe.cause or probe.reason or "unavailable")

    readings=[]
    for i in range(8 if heavy else 3):
        check()
        reason=pause()
        if reason or not healthy():
            raise InterruptedError(reason or "continuity")
        if heavy:
            if probe.room < 7680:
                raise InterruptedError("headroom")
            if i in (0,7) and not idle(check):
                raise InterruptedError("in_use")
        readings.append(probe.room)
        wait(1)
    check()
    if heavy and probe.room < 7680:
        raise InterruptedError("headroom")
    return readings


def before_stream(calls, watch, pause, healthy, inactive, resident, digest, *, probe=None, wait=time.sleep):
    """Keep the outer session's live budget. Repeat cold admission after an idle lease expired."""
    watch()
    reason=pause()
    if reason or not healthy():
        raise InterruptedError(reason or "continuity")
    if not inactive():
        raise InterruptedError("in_use")
    loaded=resident(watch)
    if not isinstance(loaded,list):
        raise InterruptedError("unavailable")
    if loaded:
        if (calls<=1 or len(loaded)!=1 or not isinstance(loaded[0],dict)
                or loaded[0].get("digest")!=digest or loaded[0].get("remote_host")):
            raise InterruptedError("in_use")
        watch()
        return []
    def idle(check):
        return inactive() and resident(check)==[]
    readings=reserve(probe or Probe(),pause,healthy,idle,heavy=True,watch=watch,wait=wait)
    reason=pause()
    if reason or not healthy():
        raise InterruptedError(reason or "continuity")
    if not idle(watch):
        raise InterruptedError("in_use")
    watch()
    return readings


def main(heavy, *, reading=False):
    from books.shelf_session import reading_pause, scheduled_pause
    if reading:
        heavy = True
    from resource_cycle import inactive
    from d2_voice_cycle import resident

    os.umask(0o077)
    desk.verify_directory(BASE)
    probe=Probe()
    try:
        readings=reserve(probe,reading_pause if reading else scheduled_pause,continuity,
                         lambda check:inactive() and resident(check)==[],heavy=heavy)
    except Exception as exc:
        # Never put HTTP error text or paths in an operations receipt.
        event=dict(step="foreground-preflight",generation_requested=False,heavy=heavy,
                   **probe.pause_fields(exc))
        if not isinstance(exc,InterruptedError):
            event["reason"]="unavailable"
        desk.append(BASE,"context-session.deferred.jsonl",event)
        print("deferred",event)
        raise SystemExit(42) from None
    print("ready",readings,"swap_mib",probe.used,"new_swapout_bytes",probe.writes[-1][1]-probe.start_writes)


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--heavy",action="store_true",help="Before model or Standard startup")
    cli.add_argument("--reading",action="store_true",
                     help="Full cold check for book reading under automatic or timed library scheduling")
    args=cli.parse_args()
    main(args.heavy,reading=args.reading)
