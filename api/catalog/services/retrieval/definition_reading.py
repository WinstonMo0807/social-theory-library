"""Collect literal definitional contexts. A spelling key never asserts shared meaning."""
import re
from collections import defaultdict
from unicodedata import normalize

from ..academic_notebook import Notebook
from ..academic_reading import digest, ensure
from .context_names import QUOTED, QUOTES
from .continuous_notes import narrow

VERSION = "word-usage-1"
AFTER = re.compile(r"^\s*[，,：:]?\s*(?:(?:这个|這個|一|这|這)(?:词|詞|概念|术语|術語))?\s*"
                   r"(?P<cue>(?:并不|並不|不|不是|並非|并非)?(?:是指|指的是|意指|指称|指稱|意味着|意味著|可定义为|可定義為|的含义是|的含義是)"
                   r"|(?:is defined as|means|refers to|does not mean)\b)", re.I)
BEFORE = re.compile(r"(?P<cue>称之为|稱之為|称作|稱作|命名为|命名為|称为|稱為|叫作|叫做|"
                    r"\b(?:we call|I call|called|known as))\s*$", re.I)
BARE = re.compile(r"(?:所谓|所謂)\s*(?P<name>[\u3400-\u9fff]{2,14}?)\s*[，,：:]?\s*"
                  r"(?P<cue>就是指|指的是|是指|意指|就是|是)")
RELEVANT = {"condition", "objection", "revision", "negation", "note", "reported", "speaker"}


def spelling(text):
    return " ".join(normalize("NFKC", text).casefold().split())


def spans(text):
    """Return actual term and marker intervals. A quotation on its own is insufficient."""
    for match in QUOTED.finditer(text):
        left, word, right = match.groups()
        if QUOTES[left] != right or word != word.strip() or not any(c.isalpha() for c in word):
            continue
        start, end = match.span(2)
        tail = text[match.end():]
        after = AFTER.match(tail)
        if after and any(c.isalnum() for c in tail[after.end():]):
            a, b = after.span("cue")
            yield "explanation", start, end, a+match.end(), b+match.end()
        else:
            before = BEFORE.search(text[:match.start()])
            if before and any(c.isalnum() for c in text[:before.start()]):
                yield "naming", start, end, *before.span("cue")
    for match in BARE.finditer(text):
        if any(c.isalnum() for c in text[match.end():]):
            yield "expression", *match.span("name"), *match.span("cue")


def collect(book, rows, run, check):
    for i, row in enumerate(rows):
        if not i % 64:
            check()
        ref = row.proof
        raw = "".join(book.verify(ref))
        for typ, a, b, lo, hi in spans(raw):
            term = narrow(book, ref, a, b)
            marker = narrow(book, ref, lo, hi)
            proofs = [dict(role=name, ref=r) for name, r in
                      (("word", term), ("marker", marker), ("source", ref))]
            flags = set(row.flags) | set(run["flags"]) | {"usage_unverified"}
            signals = set(row.signals)
            for j, name in ((i-1,"before"), (i+1,"after")):
                if 0 <= j < len(rows) and rows[j].stream == row.stream:
                    near = rows[j]
                    proofs.append(dict(role=name, ref=near.proof))
                    flags.update(near.flags)
                    signals.update(near.signals)
            # No synthesized author or interpretation. Keep all contexts as dependencies.
            word = spelling(raw[a:b])
            ensure(word and term["id"] != marker["id"], "empty_usage")
            node = dict(kind="词义核读", state="machine_candidate", edition=ref["edition"],
                        term=word, group=typ, evidence=proofs, voice="未明",
                        review_flags=sorted(flags), context_signals=sorted(RELEVANT & signals),
                        publication_eligible=False, retrieval_eligible=False,
                        statement="核对词义和发言者", scope="本处语境")
            node["id"] = digest([VERSION, book.snapshot, typ, [p["ref"]["id"] for p in proofs]])
            yield node


def project(records, books, withdrawn=()):
    """Keep both ends of a spelling index live only through surviving, verified notes."""
    visible = []
    for row in records:
        ed = row["edition"]
        if ed not in books:
            continue
        book = books[ed]
        refs = {p["role"]:p["ref"] for p in row["evidence"]}
        ensure(list(refs)[:3] == ["word","marker","source"] and len(refs) == len(row["evidence"]) and
               set(refs) <= {"word","marker","source","before","after"} and
               row["id"] == digest([VERSION, book.snapshot, row["group"], [r["id"] for r in refs.values()]])
               and row["kind"] == "词义核读" and row["voice"] == "未明" and
               not row["publication_eligible"] and not row["retrieval_eligible"] and
               "usage_unverified" in row["review_flags"], "wrong_usage")
        ensure(spelling("".join(book.verify(refs["word"]))) == row["term"], "wrong_spelling")
        raw = "".join(book.verify(refs["source"]))
        ensure(any(typ == row["group"] and narrow(book, refs["source"], a, b) == refs["word"]
                   and narrow(book, refs["source"], lo, hi) == refs["marker"]
                   for typ, a, b, lo, hi in spans(raw)), "substituted_marker")
        visible.append(row)
    notebook = Notebook(visible, books, withdrawn=withdrawn)
    groups = defaultdict(list)
    for node in notebook.graph.collection(kind="词义核读"):
        if node["id"] in notebook.notes:
            groups[node["term"]].append(node["id"])
    ensure(not notebook.graph.collection(kind="reading_lead"), "premature_use")
    return notebook, dict(groups)
