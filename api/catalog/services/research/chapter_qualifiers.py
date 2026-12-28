"""Revisit possible qualifications from the exact support chosen for each interpretation.

The scope is one continuous, first-read chapter. Only source words can seed
a match. A cue cannot confer the status of an objection or a correction.
"""
from collections import defaultdict
from dataclasses import dataclass

from ..academic_links import ResearchLinks
from ..academic_reading import digest, ensure
from ..retrieval import argument_roles as roles, chapter_threads as ct
from . import reading_context as context

VERSION = "chapter-qualifiers-1"
KINDS = dict(ct.ar.LABELS, objection="异议措辞", contrast="转折措辞")
METHODS = dict(internal="同句分句", turn="下一句转折", echo="正文原词复现")
STATES = dict(chosen="已摘取", selectable="可摘取，未选全", background="只在前后文中",
              partial="只输入部分措辞", outside="未进入这次输入")


def markers(book, row, proofs):
    """Prefer the complete grammatical range to a loose matching trigger."""
    parent = proofs[row["original"]]
    text = "".join(book.verify(parent))
    start = row["body_start"]
    spans = []
    for parsed in ct.ar.parse(text[start:]):
        fields = parsed["fields"]
        lo = min(v[0] for v in fields.values()) + start
        hi = max(v[1] for v in fields.values()) + start
        spans.append((lo, hi, parsed["kind"]))
    for a, b, kind in context.offsets(text, start):
        if kind in KINDS and not any(a < y and b > x for x,y,_ in spans):
            spans.append((a, b, kind))
    for a,b,kind in sorted(set(spans)):
        ref = ct.look.narrow(book, parent, a, b)
        ensure("".join(book.verify(ref)) == text[a:b], "shifted_marker")
        yield a,b,kind,ref


def exposure(book, row, entry, record, body, run, proof):
    """Test coverage of these actual characters, never the whole parent by association."""
    parent = row["original"]
    a,b = roles.interval(book, proof, row["focus"])
    left, right = record["start"], record["stop"]
    i = row["ordinal"]
    if row["run"] != run:
        return "outside", []
    distance = i-left if i < left else i-right+1 if i >= right else 0
    if distance:
        lo,hi = context._ranges("".join(book.verify(proof)), distance, body)
        if lo <= a and b <= hi:
            return "background", []
        return ("partial" if a < hi and b > lo else "outside"), []
    spans = []
    for part in entry["selected"]:
        if part["parent"]["id"] != parent:
            continue
        x,y = roles.interval(book, proof, part["ref"])
        if a < y and b > x:
            spans.append((x,y,part["role"]))
    cursor = a
    for x,y,_ in sorted(spans):
        if x <= cursor:
            cursor = max(cursor,y)
    return ("chosen" if cursor >= b else "selectable"), sorted({v for x,y,v in spans})


def echoes(text, known, offset=0):
    for word,a,_ in ct.look.forms(text[offset:], known):
        if word not in known and not ct.look.literal.terms(word).keys() - ct.look.literal.FILLER:
            continue
        yield word, a+offset


@dataclass
class Dossier:
    thread: ct.Thread
    graph: ResearchLinks
    proofs: dict
    order: list
    invalidators: frozenset

    def links(self):
        return [self.graph.nodes[k] for k in self.order if k in self.graph.nodes]


def build(book, plan, atlas, queue, ledger, root, records, fetch, lexicon, check, *,
          visible, withdrawn=()):
    """Reconstruct both endpoints after authorization. Do not call on a heading with gaps."""
    off = set(withdrawn)
    off.update(e["unit"]["id"] for r in records for e in r["entries"] if e["unit"]["id"] not in visible)
    thread = ct.assemble(book, plan, atlas, queue, ledger, root, records, fetch, lexicon, check,
                         withdrawn=off)
    if thread is None or lexicon.fingerprint in off:
        return None
    locations = {r["original"]:i for i,r in enumerate(thread.rows)}
    proofs = dict(thread.proofs)
    known = {v["term"] for v in lexicon.entries.values() if v["kind"] != "work" and
             v["trust"] in ("authoritative","verified")}
    postings, supports, selected = defaultdict(list), defaultdict(list), {}
    inputs = {p["input"]:r for r in thread.group["runs"] for p in queue["runs"][r]["packets"]}
    # A second withdrawal check on an already assembled neighbourhood must also
    # catch context fragments and response ids that are not links in the graph.
    dependencies = {book.snapshot, thread.group["id"], lexicon.fingerprint}
    dependencies.update(book.source.get(k) for k in ("work","edition","rev","revision","asset","scope"))
    for row in thread.rows:
        dependencies.update((row["id"],row["initial"],row["response"]))
    lines = {}
    for record in records:
        check()
        handle = record["source"]["initial"]
        if handle not in inputs:
            continue
        run = inputs[handle]
        dependencies.add(record["id"])
        dependencies.update(record["source"].get(k) for k in ("input","response","retry_of"))
        for ref in record["context"]:
            dependencies.add(ref["id"])
            dependencies.update(seg["page_id"] for seg in ref["segments"])
        if run not in lines:
            lines[run] = ct.rq.reopen(book, plan, atlas, queue, run, queue["model"], check)
        body = context._input(book, lines[run], record)
        for entry in record["entries"]:
            uid = entry["unit"]["id"]
            if uid not in visible or uid not in thread.graph.nodes:
                continue
            ensure(uid not in selected, "repeated_draft")
            selected[uid] = (entry, record, body, run)
            for part in entry["selected"]:
                if part["role"] != "supports":
                    continue
                i = locations[part["parent"]["id"]]
                origin = thread.rows[i]
                pid = part["ref"]["id"]
                ensure(origin["part"] == record["id"] and [uid,"supports",pid] in origin["uses"]
                       and part["ref"] == proofs[pid], "missing_basis")
                if ct.look.body_start(book, part["ref"], proofs[origin["heading"]]):
                    continue
                supports[i].append((uid, pid))
                for word,a in echoes("".join(book.verify(part["ref"])), known):
                    postings[word].append((uid, i, pid, a))

    edges = {}
    for j,target in enumerate(thread.rows):
        check()
        ref = proofs[target["original"]]
        signals = list(markers(book, target, proofs))
        if not signals:
            continue
        # A shared word is a reason to compare. No query, draft prose, other
        # selected roles or first-pass classification may generate a match.
        candidates = {}
        for word,b in echoes("".join(book.verify(ref)), known, target["body_start"]):
            for uid,i,pid,a in postings.get(word, ()):
                if i == j:
                    continue
                score = (word in known, len(word), -abs(i-j), -a, -b)
                if uid not in candidates or candidates[uid][0] < score:
                    candidates[uid] = score,i,pid,a,b,len(word)
        for _,_,kind,focus in signals:
            choices = {u:("echo", i, pid, (a,b,length))
                       for u,(_,i,pid,a,b,length) in candidates.items()}
            if kind == "contrast" and j and thread.rows[j-1]["run"] == target["run"]:
                for uid,pid in supports[j-1]:
                    choices.setdefault(uid, ("turn",j-1,pid,None))
            for uid,pid in supports[j]:
                choices[uid] = ("internal",j,pid,None)
            for uid,(method,i,pid,pair) in choices.items():
                check()
                entry,record,body,run = selected[uid]
                visibility, assigned = exposure(book, dict(target,focus=focus), entry, record, body, run, ref)
                origin = thread.rows[i]
                traces = [pid, origin["original"], ref["id"], focus["id"]]
                match = []
                proofs[focus["id"]] = focus
                if pair:
                    a,b,size = pair
                    one = ct.look.narrow(book, proofs[pid], a, a+size)
                    two = ct.look.narrow(book, ref, b, b+size)
                    ensure("".join(book.verify(one)) == "".join(book.verify(two)), "different_text")
                    for item in (one,two):
                        traces.append(item["id"])
                        match.append(item["id"])
                        proofs[item["id"]] = item
                node = ct._draft("qualification_check", traces,
                    list(dict.fromkeys([uid, origin["id"], target["id"]])),
                    edition=book.source["edition"], group=thread.group["id"], version=VERSION,
                    proposal=uid, input=record["source"]["input"], source_index=i, target_index=j,
                    basis=pid, focus=focus["id"], category=kind, method=method, visibility=visibility,
                    roles=assigned, match=match, meaning="unverified", lexicon=lexicon.fingerprint)
                ensure(node["id"] not in edges, "duplicate_path")
                edges[node["id"]] = node
    graph = ResearchLinks([*thread.graph.nodes.values(), *edges.values()], proofs.keys(), withdrawn=off)
    check()
    dependencies.update(thread.proofs)
    dependencies.update(seg["page_id"] for p in thread.proofs.values() for seg in p["segments"])
    dependencies.discard(None)
    return Dossier(thread, graph, proofs, list(edges), frozenset(dependencies))


def candidates(summary):
    return [g for g in summary["groups"] if g["kind"] == "chapter" and not g["issues"]
            and g["counts"]["drafts"]]


def dossiers(review, packets, part, load, lexicon, check, *, withdrawn=()):
    from . import compilation_receipts
    book = review.book
    entry = part["entry"]
    ensure(book.snapshot == entry["snapshot"] and part["edition"] == book.source["edition"], "wrong_revision")
    groups = candidates(part["summary"])
    if not groups:
        return
    queue = load(part["queue"])
    atlas = load(queue["atlas"])
    ledger = load(entry["ledger"])
    fetch = compilation_receipts.bound(load, ledger, entry)
    plan = book.plan(check, 780)
    for group in groups:
        check()
        result = build(book, plan, atlas, queue, ledger, group["root"], packets, fetch, lexicon,
                       check, visible=review.entries, withdrawn=withdrawn)
        if result is not None:
            ensure(result.thread.group["id"] == group["id"] and
                   result.thread.counts["lines"] == group["counts"]["lines"], "changed_chapter")
            yield result


def cards(review, dossier, query, check):
    """Group the same pair of passages once, retaining the visibility of each distinct reading."""
    from .book_review import ROLES
    rows = dossier.thread.rows
    proofs = dossier.proofs
    grouped = defaultdict(list)
    for edge in dossier.links():
        if edge["visibility"] == "chosen":
            continue
        grouped[edge["source_index"], edge["target_index"], edge["focus"], edge["category"]].append(edge)

    def where(row):
        return f'区间 {row["run"]+1} 第 {row["ordinal"]+1} 句'

    for (i,j,fid,kind), edges in grouped.items():
        check()
        source, target = rows[i], rows[j]
        heading = "".join(review.book.verify(proofs[source["heading"]])).strip()
        lines = [f'{heading} · {where(source)} → {where(target)}']
        evidence = []
        known = {}
        for edge in edges:
            uid, pid = edge["proposal"],edge["basis"]
            unit = review.entries[uid]["unit"]
            if pid not in known:
                known[pid] = len(known) + 1
                evidence.append((proofs[pid], f'依据 {known[pid]} · 机器选段'))
            reason = METHODS[edge["method"]]
            if edge["match"]:
                term = "".join(review.book.verify(proofs[edge["match"][0]]))
                reason += f'「{term}」'
            used = "、".join(ROLES[k] for k in edge["roles"])
            if used:
                reason += f' · 部分已作{used}'
            lines.append(f'依据 {known[pid]} · {reason} · {STATES[edge["visibility"]]}\n'
                         f'机器释义　{unit["statement"]}\n原稿范围　{unit["scope"] or "未写明"}')
        if target["part"] is None:
            lines.append("待查句尚未二读。")
        if source["second"] == "原文异常" or target["second"] == "原文异常":
            lines.append("初读标为异常，先核原页。")
        if source["heading"] != target["heading"]:
            evidence.append((proofs[target["heading"]], "待查处标题"))
        if source["original"] not in known and i != j:
            evidence.append((proofs[source["original"]], "依据所在原句"))
        evidence.extend([(proofs[fid], KINDS[kind]), (proofs[target["original"]], "待查处完整原句")])
        if query and not any(query in s for s in lines) and not any(
                query in "".join(review.book.verify(p)) for p,_ in evidence):
            continue
        lines.append("回原页核对两处的发言人、论证对象及适用范围。未判定学术关系。")
        yield dict(id=digest([VERSION, [e["id"] for e in edges]]),
                   kind=f'回查限定与反证 · {KINDS[kind]} · {len(edges)} 份释义',
                   text="\n".join(lines), evidence=evidence)
