"""Reuse deterministic second-reading records within one private, serial shelf operation.

A hit saves reconstruction, never the current authorization, page checks, original
receipts, edition graph, corrections or publication decision. No disk cache.
"""
from collections import OrderedDict
from contextlib import contextmanager
import json
import zlib

from ..academic_reading import digest, ensure
from . import book_compilation as bc, compilation_receipts


class ReplayWindow:
    def __init__(self, limit=12 * 1024 * 1024):
        ensure(type(limit) is int and limit >= 0, "bad_window")
        self.limit = limit
        self._records = OrderedDict()
        self.used = self.hits = self.misses = 0
        self._active = False

    def clear(self):
        self._records.clear()
        self.used = 0

    def _drop(self, edition):
        if edition in self._records:
            self.used -= len(self._records.pop(edition)[1])

    @contextmanager
    def batch(self, books, current):
        """One holder per authorized operation. Discard on any interruption or withdrawal."""
        ensure(not self._active, "overlapping_replay")
        self._active = True
        try:
            current()
            books = dict(books)
            for ed, (stamp, _) in list(self._records.items()):
                if books.get(ed) != stamp:
                    self._drop(ed)

            @contextmanager
            def recover(book, part, artifact, watch):
                ensure(self._active and self._reader is recover, "expired_replay")
                current()
                ed = book.source["edition"]
                ensure(ed in books and part["edition"] == ed and digest(part) == books[ed]
                       and part["entry"]["snapshot"] == book.snapshot, "changed_volume")
                yield self._recover(book, part, books[ed], artifact, watch)
                current()

            self._reader = recover
            yield recover
            current()
        except BaseException:
            self.clear()
            raise
        finally:
            self._active = False
            self._reader = None

    def _recover(self, book, data, stamp, artifact, watch):
        # The archive verifies each immutable body. A reply is bound to its input too.
        watch()
        entry = data["entry"]
        queue = artifact(data["queue"])
        atlas = artifact(queue["atlas"])
        history = artifact(data["legacy"])
        ledger = artifact(entry["ledger"])
        reply = compilation_receipts.bound(artifact, ledger, entry)
        ed = book.source["edition"]
        if ed in self._records and self._records[ed][0] == stamp:
            for handle, signature in ledger["replies"].items():
                watch()
                reply(handle, signature)
            for row in entry["bindings"]:
                watch()
                reply(row[3], row[4])
            records = json.loads(zlib.decompress(self._records[ed][1]))
            watch()
            view = bc.oc.project(book, records)
            ensure(digest(view.dependency_map()) == entry["graph"], "changed_projection")
            self._records.move_to_end(ed)
            self.hits += 1
        else:
            records, view, summary = bc.replay(book, book.plan(watch, 780), atlas, queue,
                                               history, ledger, entry, reply, watch)
            ensure(summary == data["summary"], "different_summary")
            self.misses += 1

        # Both replay and project verify every record ID against its content,
        # every original against this volume and every link against the graph.
        watch()
        ensure([r["id"] for r in records] == [b[-1] for b in entry["bindings"]], "changed_order")
        if self.limit and ed not in self._records:
            raw = json.dumps(records, ensure_ascii=False, separators=(",", ":")).encode()
            body = zlib.compress(raw, level=1)
            if len(body) <= self.limit and json.loads(raw) == records:
                while self.used + len(body) > self.limit:
                    self._drop(next(iter(self._records)))
                self._records[ed] = (stamp, body)
                self.used += len(body)
        return records, queue, view
