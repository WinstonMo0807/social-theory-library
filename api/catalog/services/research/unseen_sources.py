"""Audit source intervals missed by a frozen set of retrieval paths.

A query-specific complement over verified edition pages. No model, graph, ranking
feedback, title hint, normalized quotation or human judgment is used here.
"""
from collections import Counter, defaultdict
from hashlib import sha256
import re
from unicodedata import normalize

from ..academic_reading import ensure

VERSION = "source-complement-1"
WIDTH = 420
_HAN = r"\u3400-\u9fff\U00020000-\U000323af"
_TOKENS = re.compile(r"[" + _HAN + r"]+|[a-z]{3,}")
_GAPS = re.compile(r"(?<=[" + _HAN + r"])\s+(?=[" + _HAN + r"])")


def terms(value):
    """Distinct adjacent Han pairs and Latin words. No translation or synonym inference."""
    text = _GAPS.sub("", normalize("NFKC", value).casefold())
    words = set()
    for word in _TOKENS.findall(text):
        if word.isascii():
            words.add(word)
        else:
            words.update(word[i:i+2] for i in range(len(word)-1))
    return words


def union(ranges, length):
    intervals = []
    for a,b in sorted(ranges):
        ensure(type(a) is type(b) is int and 0 <= a < b <= length,"invalid_exclusion")
        if intervals and a <= intervals[-1][1]:
            intervals[-1][1] = max(b,intervals[-1][1])
        else:
            intervals.append([a,b])
    return intervals


def uncovered(spans, mask):
    """Never glue the left and right parts of a removed passage into a quote."""
    pending = []
    for n,a,b in spans:
        for left,right in mask.get(n,()):
            if left >= b:
                break
            if right <= a:
                continue
            if a < left:
                pending.append((n,a,left))
            if pending:
                yield pending
                pending = []
            a = min(b,right)
            if a==b:
                break
        if a < b:
            pending.append((n,a,b))
    if pending:
        yield pending


def excludes(book, masks, questions):
    ensure(set(masks)<=questions, "foreign_question")
    result = {}
    for qid,raw in masks.items():
        pages = defaultdict(list)
        for page,a,b in raw:
            ensure(type(page) is int and 1<=page<=len(book.pages), "foreign_page")
            pages[page].append((a,b))
        result[qid] = {n:union(rows,len(book.pages[n-1].text)) for n,rows in pages.items()}
    return result


def coverage(order, book, queries, masks, check):
    """One streaming traversal, about one best candidate per stratum per question per book."""
    ensure(queries and all(type(k) is str and type(v) is str and v.strip() for k,v in queries.items()),
           "empty_questions")
    blocked = excludes(book,masks,set(queries))
    by_page = defaultdict(set)
    for qid,by_number in blocked.items():
        for n in by_number:
            by_page[n].add(qid)
    index = defaultdict(set)
    for qid,text in queries.items():
        for token in terms(text):
            index[token].add(qid)
    def matches(text):
        return Counter(qid for token in terms(text) for qid in index.get(token,()))

    counts = {q:Counter() for q in queries}
    best = {q:{} for q in queries}
    seeds = {q:sha256((order+"|"+q+"|"+book.snapshot).encode()) for q in queries}
    lengths = Counter()
    visited = [0]*len(book.pages)
    def consider(q,serial,spans,hits,size,visible,across):
        c = counts[q]
        c["remaining"] += size
        if not visible:
            c["whitespace"] += size
            return
        c["units"] += 1
        c["nonspace"] += visible
        c["lexical"] += int(hits>0)
        c["across"] += int(across)
        draw = seeds[q].copy()
        draw.update(serial)
        tie = draw.hexdigest()
        def keep(group,weight):
            prior = best[q].get(group)
            if prior is None or (-weight,tie) < (-prior["score"],prior["tie"]):
                best[q][group] = dict(score=weight,tie=tie,spans=[list(s) for s in spans])
        keep("control",0)
        if hits:
            keep("wording",hits)
            if across:
                keep("boundary",hits)

    for i,(_,spans) in enumerate(book.windows(WIDTH)):
        if i%64==0:
            check()
        seen = set()
        for n,a,b in spans:
            ensure(visited[n-1]==a and a<b<=len(book.pages[n-1].text),"source_gap")
            visited[n-1] = b
            seen.update(by_page.get(n,()))
        lengths["windows"]+=1
        def material(part):
            return [book.pages[n-1].text[a:b] for n,a,b in part]
        strings = material(spans)
        text = "".join(strings)
        full = len(text)
        nonspace = len("".join(text.split()))
        across = len({n for (n,_,_),s in zip(spans,strings,strict=True) if s.strip()})>1
        lengths.update(characters=full,nonspace=nonspace)
        tally = matches(text)
        serial = f"{i}:0".encode()
        for q in queries:
            if q not in seen:
                consider(q,serial,spans,tally[q],full,nonspace,across)
                continue
            retained = 0
            for j,part in enumerate(uncovered(spans,blocked[q])):
                if part==spans:
                    retained = full
                    consider(q,serial,spans,tally[q],full,nonspace,across)
                    break
                pieces = material(part)
                literal = "".join(pieces)
                retained += len(literal)
                across_part = len({n for (n,_,_),s in zip(part,pieces,strict=True) if s.strip()})>1
                consider(q,f"{i}:{j}".encode(),part,matches(literal)[q],len(literal),
                         len("".join(literal.split())),across_part)
            counts[q]["excluded"] += full-retained
    ensure(all(n==len(p.text) or (not n and not p.text.strip())
               for n,p in zip(visited,book.pages,strict=True)),"incomplete_source")
    lengths["pages"] = len(visited)
    lengths["blank_pages"] = sum(not p.text.strip() for p in book.pages)
    for q,c in counts.items():
        removed = sum(b-a for n,rs in blocked.get(q,{}).items() if visited[n-1] for a,b in rs)
        ensure(removed==c["excluded"] and c["remaining"]+removed==lengths["characters"],
               "coverage_mismatch")
        for pick in best[q].values():
            proof = book.evidence(pick["spans"])
            ensure("".join(book.verify(proof)).strip(),"blank_evidence")
            pick["source"] = proof
    check()
    return dict(snapshot=book.snapshot,edition=book.source["edition"],lengths=dict(lengths),
                counts={q:dict(c) for q,c in counts.items()},best=best)


def choose(qid, per_book):
    """One control, up to two wording leads, one boundary lead. Distinct works throughout."""
    used = set()
    picked = []
    for kind in ("control","wording","wording","boundary"):
        pool = [r["best"][qid][kind] for r in per_book if kind in r["best"][qid]
                and r["best"][qid][kind]["source"]["work"] not in used]
        if pool:
            chosen = min(pool,key=lambda v:(-v["score"],v["tie"]))
            picked.append((kind,chosen))
            used.add(chosen["source"]["work"])
    return picked
