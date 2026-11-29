"""Single-process cooperative admission. No system settings or model unloading."""
from contextlib import contextmanager
from dataclasses import dataclass
import os
import ctypes
from pathlib import Path
import platform
import re
import subprocess
import threading
import time

GIB = 1024**3


class AdmissionError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Resources:
    physical: int
    available: int
    pressure: int
    swap: int
    footprint: int | None = None


def _read(args):
    return subprocess.check_output(args, text=True, timeout=2, stderr=subprocess.DEVNULL).strip()


def process_footprint(pid):
    # Apple's public rusage_info_v0 layout (bsd/sys/resource.h).
    class Usage(ctypes.Structure):
        _fields_ = [('uuid',ctypes.c_uint8*16)]+[(name,ctypes.c_uint64) for name in (
            'user_time','system_time','pkg_idle_wkups','interrupt_wkups','pageins',
            'wired_size','resident_size','phys_footprint','start','exit')]
    usage=Usage()
    proc=ctypes.CDLL('/usr/lib/libproc.dylib')
    proc.proc_pid_rusage.argtypes=[ctypes.c_int,ctypes.c_int,ctypes.c_void_p]
    proc.proc_pid_rusage.restype=ctypes.c_int
    if proc.proc_pid_rusage(pid,0,ctypes.byref(usage)) != 0:
        raise AdmissionError('resource_unavailable')
    return usage.phys_footprint


def mac_resources():
    if platform.system() != 'Darwin':
        raise AdmissionError('resource_unavailable')
    try:
        physical = int(_read(['/usr/sbin/sysctl','-n','hw.memsize']))
        pressure = int(_read(['/usr/sbin/sysctl','-n','kern.memorystatus_vm_pressure_level']))
        vm = _read(['/usr/bin/vm_stat'])
        page_size = int(re.search(r'page size of (\d+) bytes',vm)[1])
        pages = {k:int(v) for k,v in re.findall(r'^([^:]+):\s+(\d+)\.',vm,re.M)}
        available = page_size * sum(pages.get(k,0) for k in ('Pages free','Pages inactive','Pages speculative'))
        raw = _read(['/usr/sbin/sysctl','-n','vm.swapusage'])
        amount, unit = re.search(r'used\s*=\s*([\d.]+)([KMG])',raw).groups()
        swap = int(float(amount)*{'K':1024,'M':1024**2,'G':GIB}[unit])
        pid_file = Path(os.environ['STL_OMLX_PID_FILE'])
        pid = int(pid_file.read_text().strip())
        if pid <= 1:
            raise ValueError('invalid backend process')
        footprint = process_footprint(pid) + process_footprint(os.getpid())
        return Resources(physical,available,pressure,swap,footprint)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,subprocess.SubprocessError) as exc:
        raise AdmissionError('resource_unavailable') from exc


class Admission:
    # ponytail: one gateway worker serializes Metal dispatch; scale only after measured mixed-load capacity.
    def __init__(self, probe=mac_resources, *, baseline_bytes=None, clock=time.monotonic):
        self.probe, self.clock = probe, clock
        self.baseline = baseline_bytes if baseline_bytes is not None else int(os.getenv('STL_SYSTEM_BASELINE_BYTES','0'))
        self.condition = threading.Condition()
        self.running = False
        self.waiting_online = 0
        self.online = self.background = 0
        self.last_swap = None
        self.growing = 0
        self.last_sample = 0.0
        self.background_resume_at = 0.0
        self.last_observation = {}

    def resources(self, background):
        now = self.clock()
        sample = self.probe()
        if now-self.last_sample >= 5:
            self.growing = self.growing+1 if self.last_swap is not None and sample.swap > self.last_swap else 0
            self.last_swap, self.last_sample = sample.swap, now
        budget = min(10*GIB, sample.physical-self.baseline-4*GIB)
        bad = self.baseline <= 0 or budget <= 0 or sample.pressure != 1 or sample.available < 4*GIB or self.growing >= 3
        if sample.footprint is not None and sample.footprint >= budget:
            bad = True
        if bad:
            self.background_resume_at = now+60
        self.last_observation = {'pressure':sample.pressure,'available_bytes':sample.available,
            'swap_bytes':sample.swap,'ai_budget_bytes':budget,'footprint_bytes':sample.footprint,
            'sampled_monotonic':now,'background_paused':bad or now < self.background_resume_at}
        if bad or (background and now < self.background_resume_at):
            raise AdmissionError('resource_pressure')

    @contextmanager
    def slot(self, *, background=False, deadline=None, canceled=None):
        deadline = deadline or self.clock()+5
        started = self.clock()
        with self.condition:
            name = 'background' if background else 'online'
            if getattr(self,name) >= (1 if background else 2):
                raise AdmissionError('inference_busy')
            setattr(self,name,getattr(self,name)+1)
            if not background:
                self.waiting_online += 1
            try:
                while self.running or (background and self.waiting_online):
                    if (canceled and canceled()) or self.clock() >= deadline:
                        raise AdmissionError('inference_busy')
                    self.condition.wait(min(.1,max(.001,deadline-self.clock())))
                if self.clock() >= deadline:
                    raise AdmissionError("inference_busy")
                if canceled and canceled():
                    raise AdmissionError('inference_canceled')
                self.resources(background)
                self.running = True
            except BaseException:
                setattr(self,name,getattr(self,name)-1)
                raise
            finally:
                if not background:
                    self.waiting_online -= 1
        try:
            yield {'queue_ms':round((self.clock()-started)*1000), **self.last_observation}
        finally:
            with self.condition:
                self.running = False
                setattr(self,name,getattr(self,name)-1)
                self.condition.notify_all()
