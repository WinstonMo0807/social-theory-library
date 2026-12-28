"""Re-examine an adjacent sentence as a possible claim, never as automatic proof.

Caller replays authorized packets and the live register. Prior interpretations
select a place to look. Only verified original sentences reach the reader.
"""
from collections import defaultdict

from ..academic_reading import digest, ensure
from . import chapter_arguments as ca, context_reread, pending_context as pc, reading_markers


VERSION = "adjacent-arguments-1"


def _questions(view, record, fetch, parents, check):
    """Keep each unresolved use distinct even if several lead to the same request."""
    targets = [(entry["unit"]["id"], "draft", entry["unit"]["statement"])
               for entry in record["entries"] if entry["unit"]["id"] in view.entries]
    for pos, why in record["holds"]:
        if why != "missing_basis":
            continue
        src = record["source"]
        answer = fetch(src["input"], src["response"])
        ensure(digest(answer)==src["response"] and answer["input"]==src["input"]
               and answer["model"]==src["model"], "changed_answer")
        item = answer["reply"]["判断"][pos]
        if item["依据"] == []:
            targets.append((digest([record["id"],pos]), "missing_basis", item["释义"]))
    if not targets:
        return
    sources = list(pc._visible(view.book, record, parents))
    for uid, kind, statement in targets:
        check()
        areas = {k for k,_,_ in pc.overlap(view.book,sources,statement)}
        if not areas or "body" in areas:
            if kind=="missing_basis":
                yield uid,kind,None
            continue
        for side in sorted(areas):
            yield uid,kind,side


def plan(view, part, index, records, disputed, fetch, check, *, withdrawn=()):
    """One whole original packet and the whole adjacent sentence. No silent trimming."""
    book = view.book
    ensure(disputed is not None, "missing_layout")
    opened = ca.reading_passages.bind(view,part,index,disputed,check)
    blocks, positions, groups = {}, {}, {}
    for run in part["summary"]["groups"]:
        for i in run["runs"]:
            ensure(i not in groups,"overlapping_chapters")
            groups[i] = run["id"]
    for k,block in enumerate(ca.stretch(index["rows"],disputed)):
        for row in block:
            blocks[row[3]] = k
            positions[row[3]] = row[:3]
    ensure([b[-1] for b in part["entry"]["bindings"]]==[r["id"] for r in records],"wrong_records")
    packets, dependencies, contexts = {}, {}, {}
    off = set(withdrawn)
    for record in records:
        check()
        deps = context_reread.sources(book,record) | {book.snapshot}
        ensure(deps.isdisjoint(off), "withdrawn")
        dependencies[record["id"]] = deps
        contexts[record["id"]] = record["context"]
        for line in record["coverage"]:
            mid = line["id"]
            ensure(mid not in packets, "duplicate_sentence")
            packets[mid] = record["id"]
    ensure(packets.keys()==opened.keys(),"missing_sentence")
    jobs, questions, held = {}, defaultdict(list), []
    for record in records:
        check()
        _, parents, _ = reading_markers.prepare(book,record,withdrawn=off)
        body = [p["id"] for p in parents]
        ensure([opened[mid] for mid in body]==parents,"changed_packet")
        for uid,kind,side in _questions(view,record,fetch,parents,check):
            key = [uid,kind,side]
            ensure(uid not in off, "withdrawn")
            if side is None:
                held.append([key,"no_context_only_match"])
                continue
            before = side=="before"
            central = record["context"][0 if before else -1]["id"]
            ids = [central,*body] if before else [*body,central]
            if any(p["id"] in disputed for p in record["context"]):
                held.append([key,"disputed"])
                continue
            if central not in packets:
                held.append([key,"await_second_read"])
                continue
            if any(mid not in blocks for mid in ids) or len({blocks[mid] for mid in ids})!=1:
                held.append([key,"boundary"])
                continue
            run,first,stream = positions[ids[0]]
            ensure(all(positions[mid]==[run,first+i,stream] for i,mid in enumerate(ids))
                   and groups[run] not in off, "not_consecutive")
            refs = tuple(opened[mid] for mid in ids)
            if len(refs)>16 or sum(len(s) for p in refs for s in book.verify(p))>1050:
                held.append([key,"oversize"])
                continue
            # Use the same direction and original evidence for all readings of this boundary.
            # The originating proposals stay separate from the center's actual parent drafts.
            anchor = 0 if before else len(ids)-1
            home = packets[central]
            context = contexts[home]
            if any(p["id"] in disputed for p in context):
                held.append([key,"disputed"])
                continue
            origins = tuple(sorted(k for k in view.packets.get(home,())
                                   if any(s["parent"]["id"]==central and s["role"]=="supports"
                                          for s in view.entries[k]["selected"])))
            w = ca.Passage(book.snapshot,groups[run],run,first,anchor,refs,
                           tuple(packets[mid] for mid in ids),frozenset(p["id"] for p in context),origins)
            ensure(set(w.packets)=={home,record["id"]} and home!=record["id"], "wrong_parent")
            wk = w.key()
            ensure(jobs.setdefault(wk,w)==w and key not in questions[wk],"duplicate_question")
            questions[wk].append(key)
    result = {}
    for wk,w in jobs.items():
        live = {w.group,book.snapshot,wk}
        for rid in set(w.packets):
            live.update(dependencies[rid])
        live.update(case[0] for case in questions[wk])
        ensure(live.isdisjoint(off), "withdrawn")
        result[wk] = (w,questions[wk],frozenset(live))
    return result, held


def covers(narrow, chapter):
    """Require the same central sentence and all original parents in contiguous order."""
    start = narrow.first - chapter.first
    stop = start + len(narrow.refs)
    return (narrow.snapshot==chapter.snapshot and narrow.group==chapter.group and narrow.run==chapter.run
            and narrow.context==chapter.context and narrow.drafts==chapter.drafts
            and start>=0 and chapter.anchor==start+narrow.anchor and stop<=len(chapter.refs)
            and chapter.refs[start:stop]==narrow.refs and chapter.packets[start:stop]==narrow.packets)


def prior_reading(book, job, chapter, model, saved, dependencies, *, withdrawn=()):
    """A paired chapter finding can be sent for review. Never count it as a narrow answer."""
    narrow,questions,original = job
    if chapter is None or not covers(narrow,chapter) or chapter.refs==narrow.refs:
        return None
    # A clipped or unresolved chapter cannot cancel a new close reading.
    for limit in (720,1200):
        answers = [saved(ca.request(book,chapter,model,v,limit=limit)[0]) for v in range(2)]
        if any(a is None for a in answers):
            continue
        full = set(original) | {chapter.key()}
        for packet in set(chapter.packets):
            ensure(packet in dependencies and packet in dependencies[packet],"unknown_packet")
            full.update(dependencies[packet])
        prior = bind(book,(chapter,questions,full),model,answers,withdrawn=withdrawn,limit=limit)
        start = narrow.first-chapter.first
        positions = set(range(start,start+len(narrow.refs)))-{chapter.anchor}
        repeated = [row for row in prior["source"]["links"]
                    if row["index"] in positions and len(row["links"])==2]
        if repeated:
            return dict(related=prior, focus=narrow.key(), repeated=repeated,
                        narrow_answer=False, academic_acceptance=None)
    return None


def bind(book, job, model, answers, *, withdrawn=(), limit=720):
    """Two label orders are a stability check. No decision resolves an old hold."""
    window, questions, deps = job
    off = set(withdrawn)
    ensure(len(answers)==2 and all(type(a) is dict for a in answers) and questions
           and window.key() in deps and set(window.packets)<=deps
           and all(q[0] in deps for q in questions) and deps.isdisjoint(off),"inactive_pair")
    for a in answers:
        ensure(not {a["input"],digest(a)} & off, "withdrawn")
    if off:
        for order,answer in enumerate(answers):
            reading = ca.bind(book,window,model,order,answer,limit=limit)
            ensure(not off.intersection(v["id"] for v in reading["nodes"]), "withdrawn")
    report = ca.summary(book,window,model,answers,limit=limit)
    ensure(not any(off.intersection(link["links"]) for link in report["links"]), "withdrawn")
    data = dict(version=VERSION, source=report, questions=questions, depends=digest(sorted(deps)),
                publication=False, retrieval=False, academic_acceptance=None)
    ensure(digest(data) not in off, "withdrawn")
    return data
