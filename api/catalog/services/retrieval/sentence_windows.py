"""Relate authorized reading evidence to search hits, without changing citation identity.

The input is a *verified*, edition-local search plan and a current Volume. No
reader-supplied windows. This temporary view is never a publication decision.
"""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass

from ..academic_reading import digest, ensure


@dataclass(frozen=True)
class PassageCover:
    # Each entry has a physical page and half-open character offsets. None
    # means only whitespace on the revision page, never inferred content.
    parts: tuple

    @property
    def windows(self):
        return tuple(k for _, _, _, k in self.parts if k is not None)

    @property
    def restored(self):
        return sum(b - a for _, a, b, k in self.parts if k is None)


class SentenceWindows:
    """A compact frontier of ranges per page, discarded on moving to another edition."""

    def __init__(self, book, projection, check):
        info = projection["info"]
        ensure(projection["source_complete"] is True and
               all(info["source"][k] == book.source[k] for k in
                   ("work", "edition", "asset", "rev", "revision", "access", "scope")) and
               info["text_hash"] == book.source["text_hash"], "different_edition")
        self.book = book
        ranges = defaultdict(list)
        seen = set()
        for group in projection["groups"]:
            check()
            for wid, n, a, b, _, checksum, _ in group["rows"]:
                ensure(isinstance(wid, str) and wid and wid not in seen and
                       all(type(x) is int for x in (n, a, b)) and 1 <= n <= len(book.pages),
                       "invalid_window")
                text = book.pages[n-1].text
                ensure(0 <= a < b <= len(text) and digest(text[a:b]) == checksum, "window_mismatch")
                seen.add(wid)
                ranges[n].append((a, b, wid))
        ensure(len(seen) == info["expected"] > 0, "incomplete_windows")
        self.pages = {}
        for n, rows in ranges.items():
            starts, ends = [], []
            # A contained interval never advances this particular coverage calculation.
            # This does not remove the window from the search index or its ranking.
            for a, b, wid in sorted(rows, key=lambda r:(r[0], -r[1], r[2])):
                if not ends or ends[-1][0] < b:
                    starts.append(a)
                    ends.append((b, wid))
            self.pages[n] = starts, ends

    def cover(self, proof):
        """Minimum ordered cover of *all indexed positions* in one verified continuous range."""
        self.book.verify(proof)
        output = []
        previous = None
        for s in proof["segments"]:
            n, a, b = s["page_number"], s["start"], s["end"]
            if previous is not None:
                page, edge = previous
                ensure(n == page + 1 and edge == len(self.book.pages[page-1].text) and a == 0,
                       "not_continuous")
            previous = n, b
            starts, ends = self.pages.get(n, ((), ()))
            text = self.book.pages[n-1].text
            ensure(text.strip(), "blank_barrier")
            while a < b:
                i = bisect_right(starts, a)
                if i and ends[i-1][0] > a:
                    # Farthest ending interval covering the next uncovered position.
                    right, wid = ends[i-1]
                    stop = min(b, right)
                else:
                    stop = min(b, starts[i]) if i < len(starts) else b
                    ensure(not text[a:stop].strip(), "unindexed_characters")
                    wid = None
                output.append((n, a, stop, wid))
                a = stop
        result = PassageCover(tuple(output))
        ensure(result.windows, "empty_evidence")
        return result
