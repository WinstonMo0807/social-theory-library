"""Finish the pinned 58-edition sample in a single, manually started foreground process.

No shutdown requests, scheduled retries or persistent model settings. After four
calls, wait for the existing local lease to expire, then use the original idle gate.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from d2_work import BASE, desk, TrialGuard
from d2_voice_control import Serial, protection
from d2_voice_books import run


def cooldown(check, idle, wait=time.sleep):
    for _ in range(24):
        check()
        if idle():
            return
        wait(3)
    raise InterruptedError("local runtime busy")


class Batches(Serial):
    def next(self, job, key, request, shape, scope):
        if self.model and 0 < self.calls < self.maximum and self.calls % 4 == 0:
            self.store.event(job, key, "cooldown", calls=self.calls)
            def idle():
                return not self.model.http.get("/api/ps").raise_for_status().json()["models"]
            cooldown(self.check, idle)
            self.close()
        return super().next(job, key, request, shape, scope)


class Treatment:
    """Freeze the model and transformation together. Never reuse a plain-input answer."""
    def __init__(self, client, variant):
        import d2_voice_inputs as inputs
        self.client = client
        self.display = inputs.display
        self.variant = variant
        self.identity = dict(model=client.identity, variant=variant,
                             transform=sha256(Path(inputs.__file__).read_bytes()).hexdigest())

    @property
    def calls(self):
        return self.client.calls

    def next(self, job, key, request, shape, scope):
        body = self.display(request, shape, self.variant)
        return self.client.next(job+"-"+self.variant, key, body, shape, scope)


def cycle():
    from d2_voice_inputs import VARIANTS
    parser = argparse.ArgumentParser()
    parser.add_argument("--batches", type=int, choices=range(16), default=0)
    task = parser.add_mutually_exclusive_group(required=True)
    task.add_argument("--variant", choices=VARIANTS)
    task.add_argument("--validate", action="store_true", help="Only run the synthetic held-out pairs")
    args = parser.parse_args()
    os.umask(0o077)
    desk.verify_directory(BASE)
    with TrialGuard(BASE, "d2-voice-cycle") as monitor:
        def check():
            protection(monitor.check)
        check()
        from readonly import g
        from theory_jobs import Archive
        with Archive(BASE/"artifacts") as store:
            client = Batches(check, store, args.batches)
            try:
                if args.batches:
                    cooldown(check, lambda: not resident(check))
                if args.validate:
                    from d2_voice_validation import run as evaluate
                    result = evaluate(check, store, client)
                else:
                    reader = Treatment(client, args.variant)
                    result = run(check, store, reader)
                    from catalog.services.academic_reading import ensure, digest
                    key = "661cd79c82a17f8f90a95875edabfc72bc7cadf5bcff15fe7c88e07f0ff04541"
                    original, current = store.get(key), store.get(result["plan"])
                    ensure(digest(original) == key and digest(current) == result["plan"] and
                           current == dict(original, model=reader.identity), "different_samples")
                check()
            except InterruptedError:
                store.event("source-voice", "foreground", "paused", calls=client.calls)
                raise
            finally:
                client.close()
                print("usage", dict(client.usage), flush=True)
    print(json.dumps(result, ensure_ascii=False))


def resident(check):
    from theory_local import Local
    local = Local(check, lambda _: None)
    try:
        return local.http.get("/api/ps").raise_for_status().json()["models"]
    finally:
        local.http.close()


if __name__ == "__main__":
    try:
        cycle()
    except InterruptedError:
        raise SystemExit(42)
