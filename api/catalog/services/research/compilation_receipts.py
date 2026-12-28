"""Borrow ordered answers read-only. New receipts cannot be adopted by a legacy scan."""
from ..academic_reading import digest, ensure


def private_key(handle):
    return digest(["book-compilation-answer-1",handle])


def bound(fetch, ledger, entry):
    """Allow only explicit references on this particular book checkpoint."""
    keys = set(entry.get("private", ()))
    ensure(keys <= (set(ledger["replies"]) | {row[3] for row in entry["bindings"]}), "foreign_answer")

    def read(handle, stamp):
        raw = fetch(private_key(handle) if handle in keys else handle,stamp)
        ensure(raw["input"]==handle and digest(raw)==stamp, "changed_receipt")
        return raw
    return read


class Branch:
    """The existing append-only store owns the lock and writes, including truncation markers."""
    def __init__(self, store):
        self.store = store

    def get(self, handle):
        trial = self.store.get(private_key(handle))
        original = self.store.get(handle)
        if trial is not None:
            ensure(original is None or trial == original, "conflicting_answer")
            return trial
        return original

    def put(self, handle, body):
        if self.get(handle) is None:
            self.store.put(private_key(handle),body)
        ensure(self.get(handle)==body,"changed_answer")

    def step(self, job, handle, fn, guard):
        guard()
        cached = self.get(handle)
        if cached is not None:
            return cached
        return self.store.step(job,private_key(handle),fn,guard)

    def event(self, *args, **kwargs):
        self.store.event(*args, **kwargs)

    def register(self, ledger, entry):
        handles = set(ledger["replies"]) | {row[3] for row in entry["bindings"]}
        keys = sorted(h for h in handles if self.store.get(private_key(h)) is not None)
        return dict(entry,private=keys) if keys else entry
