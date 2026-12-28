"""Short-lived Mac trial guard. A sampled pressure spike stays latched until exit."""
from datetime import datetime
from pathlib import Path
import subprocess
import threading
import time


def mac_level():
    return int(subprocess.check_output(["/usr/sbin/sysctl","-n",
               "kern.memorystatus_vm_pressure_level"],timeout=3))


class TrialGuard:
    def __init__(self, base, stage, *, read=mac_level):
        self.base, self.stage, self.read = Path(base), stage, read
        self.paused = threading.Event()
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self.monitor,daemon=True)

    def log(self, filename, value):
        with (self.base/filename).open("a") as stream:
            print(datetime.now().astimezone().isoformat(timespec="seconds"),value,
                  self.stage,sep="\t",file=stream,flush=True)

    def check(self):
        with self.lock:
            if self.paused.is_set():
                raise InterruptedError("paused")
            try:
                level = self.read()
                self.log("sampled-levels.tsv",level)
            except Exception:
                level = "unavailable"
            if level not in (1,2):
                self.paused.set()
                self.log("gates.tsv",level)
                raise InterruptedError("pressure")

    def monitor(self):
        while not self.done.wait(1):
            try:
                self.check()
            except InterruptedError:
                break

    def __enter__(self):
        for i in range(3):
            if i:
                time.sleep(4)
            self.check()
        self.thread.start()
        return self

    def __exit__(self, kind, *_):
        self.done.set()
        self.thread.join()
        if kind is None:
            self.check()
