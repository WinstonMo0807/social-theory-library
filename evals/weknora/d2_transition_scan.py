"""Pre-register traceable transitions and displaced controls before local model reading."""
from collections import Counter
from pathlib import Path
from time import sleep

from d2_ordered_read import BASE, SHELF, MODEL, PILOT, key, guarded, safe, locked, sha, desk, fetch, valid
from d2_ordered_shelf import FOLDER, freeze, shelf, volume
from d2_chapter_dialogue import OUT, volumes, nominate

OLD = "0671f8ee1cfe60f843a45612b120e9242a2833e2063b016a74ff2e1895593bf3"
PREP = "89f18ebefed10c6feebe23ae814ff71ba79165f3c751e1b848de44a38be85ca0"
RESULTS = "9b304b1188fd082fa5deb358459547a79efd1a5c6e8813bd6b2016be83fa5267"
TRIAL = BASE / "transition-1"


def protocol():
    from catalog.services.retrieval import argument_evidence as ev
    return [sha(Path(m.__file__)) for m in (ev,ev.transitions,ev.transitions.rq,ev.clauses)] + [
        sha(Path(__file__)), MODEL, OLD, PREP, RESULTS, SHELF]


def old_examples(check,store):
    from catalog.services.retrieval import argument_evidence as ev
    plan = locked(OUT/"dialogue-plan.json", PREP)
    original = locked(OUT/"dialogue-results.json", RESULTS)
    valid(plan["readings"] == OLD and original["plan"] == PREP, "old_plan")
    for n,book,lines,pairs,current,logic in volumes(check,store,OLD):
        saved = plan["books"][str(n)]
        valid(key(pairs) == saved["candidates"] and saved["snapshot"] == book.snapshot, "old_pairs")
        records = []
        for p in nominate(pairs):
            i, j = p["positions"]
            req = logic.request(book, lines[i], lines[j], MODEL)
            valid(saved["selected"][p["id"]] == req[0], "old_request")
            old = store.get(req[0])
            decision = logic.bind(book,lines[i],lines[j],MODEL,old)
            valid([key(old),key(decision)] == original["entries"][req[0]], "old_response")
            left, right = lines[i], lines[j]
            feats = ev.transitions.features(book,left.row,right.row)
            feats.update(role_left=left.role,role_right=right.role,prior_gap=decision["status"],
                         same_group=left.group==right.group, skipped=j-i-1,
                         clipped=any(r and sum(map(len,book.verify(r)))>80 for r in
                                     (left.previous,left.following,right.previous,right.following)))
            for expand in (False, True):
                a, b = [ev.context(book,lines,k,expand) for k in (i,j)]
                if not expand:
                    valid(req[2]["甲"] == a["body"] and req[2]["乙"] == b["body"], "changed_local_context")
                size = sum(len(x["body"][side]) for x in (a,b) for side in ("前文","后文"))
                records.append((dict(pair=p["id"], kind=p["kind"], arm="wide" if expand else "near",
                                     ordinal=n, context=size, diagnostic=feats), a, b))
        yield book, records, current


def source(book, store, manifest):
    idx = manifest["index"][book.source["edition"]]
    q = fetch(store, idx["queue"])
    valid(idx["snapshot"]==book.snapshot==q["snapshot"] and q["model"]==MODEL,"queue")
    return fetch(store,q["atlas"]), q


def new_examples(check,store,selection,manifest):
    from catalog.services.retrieval import argument_evidence as ev
    items,access,current = shelf(check)
    for ed, choice in selection:
        n = manifest["index"][ed]["ordinal"]
        valid(n not in PILOT and ed == items[n-1]["edition"], "old_volume")
        book,plan = volume(items[n-1],access,store,check,current)
        atlas,queue = source(book,store,manifest)
        first,right,other = ev.transitions.select(book,plan,atlas,queue,choice,check)
        current()
        if other is None:
            yield book, [], current
            continue
        records = []
        for arm,left in (("intact",first), ("displaced",other)):
            diagnostic = ev.transitions.features(book,left,right)
            records.append((dict(pair=choice["id"],kind=choice["kind"],arm=arm,ordinal=n,context=0,
                                 diagnostic=diagnostic), ev.side(book,left),ev.side(book,right)))
        yield book, records, current


def experiments(check,store,selection):
    yield from old_examples(check,store)
    yield from new_examples(check,store,selection,locked(FOLDER/"shelf.json",SHELF))


def identity(book, record):
    from catalog.services.retrieval import argument_evidence as ev
    ids = []
    for meta, a, b in record:
        req = ev.request(book,a,b,MODEL)
        ids.append(dict(meta, input=req[0], source=[a["row"].proof["id"],b["row"].proof["id"]]))
    return ids


def build(check,store):
    from catalog.services.retrieval import argument_transitions as at
    TRIAL.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(TRIAL)
    manifest = locked(FOLDER/"shelf.json", SHELF)
    items,access,current = shelf(check)
    old, counts, audits, omitted = [], Counter(), {}, []
    for book, records, now in old_examples(check,store):
        old.extend(identity(book,records))
        now()
    valid(len(old)==16, "incomplete_old")
    print("diagnostics", [(v["ordinal"],v["kind"],v["diagnostic"]) for v in old[::2]],flush=True)
    for n,item in enumerate(items,1):
        ed = item["edition"]
        current()
        book,plan = volume(item,access,store,check,current)
        atlas,q = source(book,store,manifest)
        name = key([SHELF,sha(Path(at.__file__)),book.snapshot])
        stamp = store.get(name)
        if stamp is None:
            summary = at.inventory(book,plan,atlas,q,check)
            stamp = key(summary)
            current()
            store.put(stamp,summary)
            store.put(name,stamp)
        else:
            summary = fetch(store,stamp)
        valid(summary["snapshot"]==book.snapshot, "different_scope")
        audits[ed] = summary
        counts.update(summary["counts"])
        if not n%4:
            print("through",n,counts["leads"],flush=True)
            sleep(.25)
        if n in PILOT:
            omitted.append(ed)
    current()
    valid(set(audits)==set(manifest["index"]) and len(audits)==58, "missing_editions")
    skipped, available = [], {}
    while True:
        selection = at.pick(audits,omitted,3)
        needed = [row for row in selection if row[1]["id"] not in available]
        for book, records, now in new_examples(check,store,needed,manifest):
            now()
            ed = book.source["edition"]
            if not records:
                omitted.append(ed)
                skipped.append(ed)
            else:
                available[records[0][0]["pair"]] = identity(book,records)
        if all(choice["id"] in available for _,choice in selection):
            break
    chosen = old + [case for _,sel in selection for case in available[sel["id"]]]
    valid(len(chosen)==40 and len(set(c["pair"] for c in chosen))==20, "sample_size")
    data = dict(protocol=protocol(), selection=selection, skipped=skipped, roster=key(audits),
                cases=chosen, counts=dict(counts), state="diagnostic")
    current()
    print("plan",freeze(TRIAL/"plan.json",data),dict(counts),"skipped",len(skipped),flush=True)


if __name__ == "__main__":
    safe(lambda:guarded("transition-scan", build))
