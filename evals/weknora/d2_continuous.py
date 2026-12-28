"""Four complete contiguous reading intervals. Only ordinal references outside model receipts."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import sleep

from d2_chapter_pass import ATLAS, ROOT, PLAN, locked, guarded, safe, key, valid, shelf, volume, MODEL, Reader
from d2_discourse_plan import PILOT
from d2_unseen import sha, freeze, BASE
from d2_work import desk

CATALOG = "487610d380290ced5f746d86c7b1c708d9941681a71b4eed8897e171956fef0e"
FOLDER = BASE/"continuity-1"


def pilot(record, atlas):
    """First 6–16-window interval after 9% with at least 70 prior sentence fragments."""
    return next(r for r in atlas["runs"] if r["kind"] in ("chapter", "section", "provisional")
                and r["start"][0]*100 >= record["source"]["pages"]*9 and
                6 <= r["stop"]-r["first"] <= 16 and r["slots"] >= 70)


def sources(check, store, *, all_books=False):
    from catalog.services.retrieval import continuous_reading as cr
    items, access, current = shelf(check)
    maps = locked(ROOT/"chapter-map.json",ATLAS)
    catalog = locked(ROOT/"chapter-catalog.json",CATALOG)
    valid(maps["plan"] == PLAN and catalog["atlas"] == ATLAS, "changed_map")
    for n in (range(1,len(items)+1) if all_books else PILOT):
        current()
        item = items[n-1]
        record = catalog["editions"][item["edition"]]
        book, plan = volume(item,access,store,check,current)
        atlas = store.get(record["atlas"])
        previous = store.get(record["ledger"])
        valid(key(atlas) == maps["rows"][n-1] == record["atlas"] and key(previous) == record["ledger"]
              and book.source == record["source"] and atlas["plan"] == key(plan)
              and atlas["snapshot"] == book.snapshot, "changed_source")
        current()
        yield n, book, plan, atlas, previous, current, cr


def build(check, store):
    index = {}
    for n,book,plan,atlas,previous,current,cr in sources(check,store):
        run = pilot(dict(source=book.source), atlas)
        rows = list(cr.lines(book,plan,run,check))
        groups = list(cr.packets(book,rows))
        counts = cr.reconcile(book,plan,run,rows,check)
        flags = Counter(f for r in rows for f in r.flags)
        requests = [cr.request(book,rows,a,b,MODEL)[0] for a,b in groups]
        stats = dict(windows=len(counts), prior_slots=sum(counts.values()), lines=len(rows),
                     groups=len(groups), gaps=len(run["gaps"]), flags=dict(flags))
        index[str(n)] = dict(atlas=key(atlas), snapshot=book.snapshot, run=run,
            route=key([vars(r) for r in rows]), requests=requests, stats=stats)
        print(n, run["kind"], run["start"][0], run["end"][0], run["flags"], stats,flush=True)
        current()
    manifest = dict(scope=CATALOG, books=index, model=MODEL, protocol=sha(Path(cr.__file__)))
    print("plan",freeze(FOLDER/"plan.json",manifest),flush=True)


def selections(check, store, seal):
    data = locked(FOLDER/"plan.json",seal)
    valid(data["model"] == MODEL and data["scope"] == CATALOG and
          set(data["books"]) == set(map(str,PILOT)), "wrong_selection")
    for n,book,plan,atlas,previous,current,cr in sources(check,store):
        saved = data["books"][str(n)]
        run = saved["run"]
        valid(data["protocol"] == sha(Path(cr.__file__)) and saved["atlas"] == key(atlas)
              and saved["snapshot"] == book.snapshot and run == pilot(dict(source=book.source),atlas), "layout")
        rows = list(cr.lines(book,plan,run,check))
        groups = list(cr.packets(book,rows))
        valid(key([vars(r) for r in rows]) == saved["route"] and saved["requests"] ==
              [cr.request(book,rows,a,b,MODEL)[0] for a,b in groups], "prompt")
        yield n,book,plan,run,rows,groups,previous,current,cr


def roles(check, store, seal, batches):
    manifest = locked(FOLDER/"plan.json",seal)
    total = sum(len(v["requests"]) for v in manifest["books"].values())
    result = {}
    reader = Reader(check,store,batches)
    try:
        for n,book,_,run,rows,groups,_,current,cr in selections(check,store,seal):
            tally = Counter()
            for start, end in groups:
                handle, prompt, body, shape, limit = cr.request(book,rows,start,end,MODEL)
                record = reader.ask("continuous-role",handle,prompt,body,shape,current,limit)
                if record is None:
                    print("remaining",total-len(result),flush=True)
                    return
                labels = cr.bind(book,rows,start,end,MODEL,record)
                valid(handle not in result, "duplicate_request")
                result[handle] = key(record)
                tally.update(v for _,v in labels)
                current()
                if not len(result)%4:
                    print("through",len(result),total,flush=True)
                    sleep(.25)
            print("volume",n,dict(tally),flush=True)
    finally:
        reader.finish()
    current()
    valid(len(result)==total,"missing_records")
    print("roles",freeze(FOLDER/"roles.json",dict(plan=seal,replies=result)),flush=True)


def run(check,store,args):
    FOLDER.mkdir(mode=0o700, exist_ok=True)
    desk.verify_directory(FOLDER)
    if args.seal:
        roles(check,store,args.seal,args.batches)
    else:
        valid(not args.batches, "missing_plan")
        build(check,store)


if __name__=="__main__":
    p = ArgumentParser()
    p.add_argument("--seal")
    p.add_argument("--batches",type=int,choices=range(13),default=0)
    args = p.parse_args()
    safe(lambda:guarded("continuous-reading",lambda check,store:run(check,store,args)))
