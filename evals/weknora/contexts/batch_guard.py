"""Opt-in logging for a single foreground book command. Keep every protection check live."""
from argparse import ArgumentParser, REMAINDER
from contextlib import ExitStack
import runpy
import sys
import time
from unittest.mock import patch

from contexts import session

# Leave the earlier pinned trials and their log-based analyses on their original entry points.
COMMANDS = ("compiled_sources","scan_remaining","scan_sync","verify_held_readings","verify_compiled_sources")
SUMMARY = "batch-guard.jsonl"


class BatchGuard(session.TrialGuard):
    """Only group identical successful log writes. The inherited lock, polling and stop path stay intact."""
    def __init__(self, base, stage, *, read):
        super().__init__(base,stage,read=read)
        self.probe = read.__self__
        self.second = None
        self.ok = self.rows = 0
        self.least = self.peak = self.initial = None

    def log(self,filename,value):
        # TrialGuard calls log while holding its lock, after the actual sample.
        if filename!="sampled-levels.tsv" or value!=1:
            self.second = None
            return super().log(filename,value)
        p = self.probe
        self.ok += 1
        if self.initial is None:
            self.initial = str(p.used)
            self.least = self.peak = p.room
        self.least,self.peak = min(self.least,p.room),max(self.peak,p.room)
        second = int(time.time())
        if second!=self.second:
            super().log(filename,value)
            self.rows += 1
            self.second = second

    def __exit__(self,kind,*args):
        super().__exit__(kind,*args)
        # Pauses, including failures during __enter__, are recorded by session.protected.
        # Only report completed observations here. A check count never implies a completed book.
        if kind is None and not self.paused.is_set() and self.ok:
            p = self.probe
            session.desk.append(self.base,SUMMARY,dict(stage=self.stage,checks=self.ok,rows=self.rows,
                low_room_mib=self.least,high_room_mib=self.peak,start_swap_mib=self.initial,
                end_swap_mib=str(p.used),out_bytes=p.writes[-1][1]-p.start_writes))


def observed_gate(allow,base):
    """Preserve the exact inner decision and the sample it actually saw, not the last outer poll."""
    def gate(sample):
        if allow(sample):
            return True
        pressure=sample.get("pressure")
        used=sample.get("memory")
        room=(24*2**30-used)//2**20 if type(used) is int and 0<used<=24*2**30 else None
        reason=("pressure" if pressure in ("warning","critical") else
                "headroom" if pressure=="normal" and room is not None and room<7680 else "unavailable")
        status=pressure if pressure in ("normal","warning","critical") else None
        try:
            session.desk.append(base,"scan-reserve.jsonl",dict(stage="scan-remaining",pressure=status,
                                room_mib=room,limit_mib=7680,reason=reason))
        except (ValueError,OSError) as exc:
            raise InterruptedError("unavailable") from exc
        return False
    return gate


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("command",choices=COMMANDS)
    cli.add_argument("arguments",nargs=REMAINDER)
    args = cli.parse_args()
    # Isolated CLI process only. Do not change the registration or signatures of the original
    # study, or replace its Probe (the page checker supplies its own stricter variant).
    name = "books."+args.command
    with ExitStack() as stack:
        stack.enter_context(patch.object(session,"TrialGuard",BatchGuard))
        stack.enter_context(patch.object(sys,"argv",[name,*args.arguments]))
        if args.command=="scan_remaining":
            from books import argument_length as page
            stack.enter_context(patch.object(page,"room_for_model",observed_gate(page.room_for_model,session.ROOT)))
        runpy.run_module(name,run_name="__main__")
