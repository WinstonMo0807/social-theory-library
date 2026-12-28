"""Quotation punctuation, independent of claims, speakers and the language model.

Match within a direct outline interval and stop at every blank page. A dangling
opener is a single location to check, never an attribution across the book.
"""
from collections import Counter
import re

from ..academic_reading import digest, ensure
from .continuous_reading import sequences
from .speech_evidence import QUOTE

VERSION = "quotation-scope-1"
TOKEN = re.compile("[" + re.escape("".join(QUOTE)+"".join(QUOTE.values())) + "]")


def intervals(book, plan, run, check):
    """Return exact physical marks. An unmatched close never consumes an outer pair."""
    for group in sequences(book,plan,run,check):
        stack = []
        def event(left, right, flags):
            ensure(left or right, "missing_marker")
            return dict(open=left, close=right, flags=sorted(flags))
        for i, (_,_,n,a,b,_) in enumerate(group):
            if i%32 == 0:
                check()
            text = book.pages[n-1].text
            for m in TOKEN.finditer(text,a,b):
                pos, char = m.start(), m.group()
                here = [n,pos,char]
                if (char in ("’","‘") and pos > 0 and pos+1 < len(text)
                    and all(v.isascii() and v.isalpha() for v in [text[pos-1],text[pos+1]])):
                    yield event(None,here,{"word_internal"})
                elif stack and char == QUOTE[stack[-1][0][2]]:
                    opener, flags = stack.pop()
                    if opener[0] != n:
                        flags.add("physical_join")
                    yield event(opener,here,flags)
                elif char in QUOTE:
                    flags = set()
                    if stack:
                        stack[-1][1].add("nested")
                        flags.add("nested")
                    if char == '"':
                        flags.add("straight")
                    if stack and char == stack[-1][0][2]:
                        stack[-1][1].add("repeated_opener")
                        flags.add("repeated_opener")
                    stack.append((here,flags))
                else:
                    flags = {"unmatched_close"}
                    if stack:
                        stack[-1][1].add("mixed_closers")
                        flags.add("mixed_closers")
                    yield event(None,here,flags)
        for opener, flags in stack:
            yield event(opener,None,flags | {"unmatched_open"})


def markers(book, record):
    result = []
    for field in ("open", "close"):
        if record[field]:
            n, i, mark = record[field]
            proof = book.evidence([(n,i,i+1)])
            ensure(book.verify(proof) == [mark], "moved_marker")
            result.append(proof)
    return result


def audit(book, plan, run, check):
    rows = list(intervals(book,plan,run,check))
    expected = []
    for i in range(run["first"],run["stop"]):
        for n,a,b in plan["parts"][i]["ranges"]:
            expected.extend((n,k,c) for k,c in enumerate(book.pages[n-1].text[a:b],a)
                            if c in QUOTE or c in QUOTE.values())
    seen = sorted(tuple(r[side]) for r in rows for side in ("open","close") if r[side])
    ensure(expected == seen and len(seen) == len(set(seen)), "punctuation_coverage")
    counts = Counter(f for r in rows for f in r["flags"])
    counts.update(markers=len(seen),pairs=sum(bool(r["open"] and r["close"]) for r in rows))
    return dict(counts=dict(counts), records=rows, id=digest([VERSION,book.snapshot,run,rows]))
