"""Extra per-invocation budget for local chapter inference. No system settings are changed."""
from contextlib import contextmanager
from subprocess import SubprocessError
from time import time_ns, monotonic

DEFAULT_SWAP_MIB = 1024


class ChapterBudget:
    def __init__(self, store, sample, limit_mib=DEFAULT_SWAP_MIB):
        if type(limit_mib) is not int or limit_mib<=0:
            raise ValueError("invalid_swap_budget")
        self.store, self.sample = store, sample
        self.limit = limit_mib * 2**20
        self.baseline = None
        self.previous = {}
        self.key = str(time_ns())
        self.stopped = False
        self.next_sample = 0

    def before_request(self, calls):
        self.measure(calls, "before")

    def after_receipt(self, calls):
        """Also check the last response in the batch, once its answer or truncation is saved."""
        self.measure(calls, "saved")

    def measure(self, calls, stage):
        if self.stopped:
            raise InterruptedError("chapter budget already paused")
        try:
            point = self.sample(self.previous)
        except (OSError,ValueError,SubprocessError):
            point = {}
        self.next_sample = monotonic() + 2
        if not isinstance(point,dict):
            point = {}
        self.previous = point
        used = point.get("swap")
        state = point.get("pressure")
        if type(used) is not int or used<0 or state not in {"normal","warning"}:
            reason = "unavailable_or_critical"
            delta = None
        else:
            if self.baseline is None:
                self.baseline = used
            delta = used - self.baseline
            reason = "swap_growth" if delta>=self.limit else None
        self.stopped = bool(reason)
        self.store.event("chapter-budget",self.key,"paused" if reason else "sample",stage=stage,
                         calls=calls,reason=reason,pressure=state,swap=used,delta=delta,
                         limit=self.limit,memory=point.get("memory"),cpu=point.get("cpu"),gpu=point.get("gpu"))
        if reason:
            raise InterruptedError(reason)

    def monitor(self, client, calls, check):
        """Preserve the local client's existing transport and short lease. One foreground stream."""
        budget=self
        class Observed:
            @contextmanager
            def stream(self, *args, **kwargs):
                with client.stream(*args,**kwargs) as response:
                    self.response=response
                    yield self

            def raise_for_status(self):
                return self.response.raise_for_status()

            def iter_lines(self):
                for line in self.response.iter_lines():
                    yield line
                    # generate() returns on the final frame. Sample between frames, so a
                    # completed answer always reaches the archive before the next swap test.
                    if monotonic()>=budget.next_sample:
                        check()
                        budget.measure(calls,"stream")
        return Observed()
