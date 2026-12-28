"""Foreground trial guard. Keep sealed trial identities independent of host load."""
from argparse import ArgumentParser
from collections import deque
import ctypes
from decimal import Decimal
from functools import cache
import os
import re
import subprocess
import sys
import time

from d2_discourse_plan import ROOT,BASE,desk,safe,valid
from pressure_guard import TrialGuard,mac_level


# Historical reference for old clients. A level reading alone cannot date swapped pages.
START = Decimal("3996.25")
DELTA = Decimal(1024)
# The two frozen study constructors still write these literal values. Never
# reinterpret a ceiling from the independent scheduler's book_run.Guard.
STUDY_LIMITS = (Decimal("4847.31"), Decimal("3470.38"))
MIB = 2**20
FIRST = "bb24c68992a9ad8ff38ec7e5ec81bb2ba6abd95074fdc5a729676b51bfaa8e4b"
SECOND_PLAN = "3125287fa075760c5dd77d88bce46b5d146fcf71c06e052f3b037464c279ce92"
STEPS = ("retry","measure","verify-retry","claims","verify-claims")


def swap_mib():
    sampled = subprocess.check_output(["/usr/sbin/sysctl","-n","vm.swapusage"],timeout=3,text=True)
    match = re.search(r"\bused\s*=\s*([0-9]+(?:\.[0-9]+)?)M\b",sampled)
    if not match:
        raise InterruptedError("unknown_swap")
    return Decimal(match[1])


@cache
def capacity():
    return int(subprocess.check_output(["/usr/sbin/sysctl","-n","hw.memsize"],timeout=3))


def vm_activity():
    vm = subprocess.check_output(["/usr/bin/vm_stat"],timeout=3,text=True)
    return parse_activity(vm, capacity())


def parse_activity(vm, total):
    # Same resident estimate as operations_host.sample, plus cumulative page writes.
    size = int(re.search(r"page size of (\d+) bytes",vm)[1])
    pages = {k:int(v) for k,v in re.findall(r"^([^:\n]+):\s+(\d+)\.$",vm,re.M)}
    used = size * sum(pages[k] for k in
                      ("Pages wired down","Anonymous pages","Pages occupied by compressor"))
    if size <= 0 or not 0 < used <= total:
        raise ValueError("invalid_vm")
    return (total-used)//MIB, pages["Swapouts"]*size


@cache
def _sysctl():
    # Cache the libc entry point only. Never reuse a pressure reading.
    call = ctypes.CDLL(None, use_errno=True).sysctlbyname
    call.argtypes = (ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                     ctypes.c_void_p, ctypes.c_size_t)
    call.restype = ctypes.c_int
    return call


def pressure_level():
    """Read the same Darwin sysctl at every checkpoint without spawning a process per link."""
    if sys.platform != "darwin":
        return mac_level()
    value = ctypes.c_int()
    size = ctypes.c_size_t(ctypes.sizeof(value))
    status = _sysctl()(b"kern.memorystatus_vm_pressure_level", ctypes.byref(value),
                      ctypes.byref(size), None, 0)
    if status or size.value != ctypes.sizeof(value):
        raise OSError("pressure_unavailable")
    return value.value


class Probe:
    """Called under TrialGuard's lock, including while waiting for the first response frame."""
    def __init__(self,level=pressure_level,swap=swap_mib,released=lambda:desk.request(BASE)=="release",
                 activity=vm_activity):
        self.level,self.swap,self.released = level,swap,released
        self.activity = activity
        self.writes = deque()
        self.start_writes = self.room = self.cause = None
        self.used,self.pressure,self.reason = None,None,None
        self.limit = START+DELTA
        self.next_poll = 0

    def sample(self, now):
        self.used = self.swap()
        self.room, written = self.activity()
        if (not self.used.is_finite() or self.used < 0 or type(self.room) is not int
                or type(written) is not int or written < 0):
            raise ValueError("invalid_counters")
        if not self.writes:
            # Sealed clients set old absolute ceilings before their first read.
            # Establish the live budget only with both pressure and VM telemetry.
            study = getattr(sys.modules.get("scholar.edition_trial"),"StrictProbe",())
            historical = self.limit == START+DELTA or (
                isinstance(self,study) and self.limit in STUDY_LIMITS)
            self.historical_limit = self.limit if historical else None
            if historical:
                self.limit = self.used + DELTA
            self.start_writes = written
        elif written < self.writes[-1][1]:
            raise ValueError("counter_reset")
        self.limit = min(self.limit,self.used+DELTA)
        while len(self.writes)>1 and self.writes[1][0] <= now-8:
            self.writes.popleft()
        self.writes.append((now,written))
        if self.room < (4096 if len(self.writes)==1 else 2048):
            self.reason,self.cause = "pressure","headroom"
        elif self.used >= self.limit:
            self.reason,self.cause = "swap","net_growth"
        elif written-self.start_writes >= DELTA*MIB:
            self.reason,self.cause = "swap","cumulative_writes"
        elif written-self.writes[0][1] >= 64*MIB:
            self.reason,self.cause = "swap","recent_writes"

    def pause_fields(self, exc):
        """Only approved diagnostics. Never copy paths, request text or client errors."""
        cause=self.cause
        if not self.reason and isinstance(exc,InterruptedError):
            why=str(exc)
            if why in ("headroom","continuity","scheduler_paused","scheduler_unavailable",
                       "foreground_health_pending","site_health_pending","in_use","not_idle",
                       "unavailable","model_keepalive_only"):
                cause=why
        fields=dict(pressure=self.pressure,room_mib=self.room,cause=cause,
                    swap_mib=str(self.used) if self.used is not None and self.used.is_finite() and self.used>=0 else None,
                    limit_mib=str(self.limit) if self.writes else None,
                    reason=self.reason or "idle_or_budget")
        if self.writes:
            fields["recent_out_bytes"]=self.writes[-1][1]-self.writes[0][1]
            fields["total_out_bytes"]=self.writes[-1][1]-self.start_writes
        return fields

    def read(self):
        """Give TrialGuard the actual reason instead of converting a known stop to an unknown sample."""
        try:
            return self()
        except InterruptedError:
            if self.reason=="pressure" and self.pressure==2:
                return "warning"
            if self.reason=="pressure" and self.pressure not in (None,1):
                return self.pressure
            return self.reason or "unavailable"

    def __call__(self):
        if self.reason:
            raise InterruptedError(self.reason)
        try:
            self.pressure = self.level()
            if type(self.pressure) is not int or self.pressure!=1:
                self.reason = "pressure"
            elif not self.released():
                self.reason = "operator"
            elif time.monotonic()>=self.next_poll:
                self.sample(time.monotonic())
                self.next_poll = time.monotonic()+.5
        except Exception as exc:
            self.reason = "unavailable"
            raise InterruptedError(self.reason) from exc
        if self.reason:
            raise InterruptedError(self.reason)
        return self.pressure


def advance(run,check,store,source,latest,after,plan,ready):
    """Reconcile orphan receipts first. If the cursor moved, require a new explicit invocation."""
    before = latest()
    if plan:
        valid(before and before["plan"]==plan and before["checkpoint"]==after,"stale_permission")
    run(check,store,source,None)
    current = latest()
    valid(current,"missing_preview")
    if not plan or current!=before or not current["counts"].get("pending"):
        return
    check()
    if not ready():
        raise InterruptedError("not_idle")
    check()
    run(check,store,source,plan)
    saved = latest()
    valid(saved["plan"]==plan and saved["counts"].get("pending",0)<before["counts"]["pending"],
          "no_saved_progress")


def step(check,store,args):
    from catalog.services.research import context_review as cr
    from resource_cycle import inactive
    from d2_voice_cycle import resident
    from contexts import retry,fixed_claims
    first = desk.last(BASE/cr.retry.rr.STATUS)
    second = desk.last(BASE/cr.retry.STATUS)
    valid(first["checkpoint"]==FIRST and second["original"]==FIRST and
          second["plan"]==SECOND_PLAN,"changed_trial")
    if args.step=="measure":
        from contexts.measure import run
        return run(check,store)
    if args.step=="verify-retry":
        from contexts.verify_retry import audit
        return audit(check,store)
    if args.step=="verify-claims":
        from contexts.verify_claims import audit
        return audit(check,store)
    if args.step=="claims":
        source,script,path = second["checkpoint"],fixed_claims,BASE/cr.STATUS
    else:
        source,script,path = FIRST,retry,BASE/cr.retry.STATUS
    def idle():
        return mac_level()==1 and inactive() and not resident(check) and mac_level()==1
    advance(script.run,check,store,source,lambda:desk.last(path),args.after,args.plan,idle)


def protected(name,requested,work):
    os.umask(0o077)
    desk.verify_directory(BASE)
    desk.verify_directory(ROOT)
    probe = Probe()
    try:
        # No Django connection, model client or archive lock until three successive safe samples.
        with TrialGuard(ROOT,name,read=probe.read) as guard:
            from readonly import g
            from theory_jobs import Archive
            with Archive(BASE/"artifacts") as store:
                guard.check()
                try:
                    work(guard.check,store)
                    guard.check()
                except InterruptedError:
                    store.event(name,"foreground","paused")
                    raise
    except InterruptedError as exc:
        event = dict(step=name,generation_requested=requested,**probe.pause_fields(exc))
        desk.append(BASE,"context-session.deferred.jsonl",event)
        print("deferred",event,flush=True)
        raise


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("step",choices=STEPS)
    parser.add_argument("--after")
    parser.add_argument("--plan")
    args = parser.parse_args()
    if bool(args.after)!=bool(args.plan) or (args.plan and args.step not in ("retry","claims")):
        parser.error("Supply both --after and --plan only for a single generation batch.")
    safe(lambda:protected("context-step-"+args.step,bool(args.plan),lambda check,store:step(check,store,args)))
