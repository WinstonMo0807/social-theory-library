"""Resolve the new chapter trial on top of the immutable reading ledger. No generation."""
from collections import Counter

from d2_chapter_map import mapped
from d2_chapter_pass import ATLAS, ROOT, PLAN, locked, guarded, safe, key, valid, shelf, volume, MODEL
from d2_unseen import freeze, BASE, SHA
from d2_verify import SNAPSHOTS
from d2_work import desk

COVERAGE = "7632a1edfa68aaa3575e5229f3ac13d12172103a1fbdad17b8299d0f5de536ad"
CHAPTER = "07692eac56191c8f6d20fd295a383c36bba3ff84bf0607be282283de971d420a"


def run(check,store):
    from catalog.services.retrieval import chapter_graph as cg, chapter_ledger as ledger
    items, access, current = shelf(check)
    receipt = locked(ROOT/"chapter-review.json",CHAPTER)
    expectations = dict(receipt["responses"])
    def fetch(k):
        value = store.get(k)
        valid(key(value)==expectations[k],"wrong_answer")
        return value
    atlas = locked(ROOT/"chapter-map.json",ATLAS)
    plans = locked(ROOT/"plan.json",PLAN)
    coverage = store.get(COVERAGE)
    leaves = store.get(SNAPSHOTS["leaves"])
    valid(key(coverage)==COVERAGE and key(leaves)==SNAPSHOTS["leaves"] and
          receipt["model"]==coverage["model"]==MODEL and coverage["scope"]==leaves["scope"]==SHA,
          "prior_manifest")
    rows = {}
    total, paragraphs = Counter(), Counter()
    for n,item in enumerate(items,1):
        book,plan = volume(item,access,store,check,current)
        row,outline = mapped(store,check,book,plan,n,plans)
        valid(key(outline)==atlas["rows"][n-1],"changed_structure")
        ed,k = coverage["data"][n-1]
        legacy = store.get(k)
        valid(ed==item["edition"] and key(legacy)==k and ed not in rows,"changed_ledger")
        readings, drafts = {}, {}
        if ed==receipt["source"]["edition"]:
            j = next(j for j,r in enumerate(outline["runs"]) if r["group"]==receipt["group"])
            left, right = outline["runs"][j:j+2]
            readings,drafts = cg.reread(book,plan,row,left,MODEL,fetch,check)
            checks = cg.assessments(book,plan,row,MODEL,readings,drafts,fetch,check)
            graph,_ = cg.build(book,plan,outline,left,right,readings,drafts,reviews=checks)
            valid(key(graph.nodes)==receipt["graph"],"changed_graph")
        change = ledger.combine(plan,row["assignments"],store.get(leaves["keys"][n-1]),
                                legacy,readings,drafts,check)
        current()
        store.put(key(change),change)
        total.update(change["counts"])
        paragraphs.update(change["leaves"])
        rows[ed] = dict(source=book.source, atlas=key(outline), ledger=key(change),
                        segmentation=plans["rows"][n-1], runs=len(outline["runs"]))
        if not n%10:
            print("checked",n,flush=True)
    valid(total["chapter_slots"]==73 and total["books"]==58 and total["windows"]==26417 and
          total["visited"]==coverage["totals"]["visited"]+total["chapter_windows"]-total["overlap"],
          "missing_readings")
    current()
    report = dict(prior=COVERAGE,chapter=CHAPTER,atlas=ATLAS,editions=rows,
                  counts=dict(total),leaves=dict(paragraphs))
    print(freeze(ROOT/"chapter-catalog.json",report),dict(total),dict(paragraphs),flush=True)
    status(check,store)


def status(check,store):
    _,_,current = shelf(check)
    report = locked(ROOT/"chapter-catalog.json",
                    "487610d380290ced5f746d86c7b1c708d9941681a71b4eed8897e171956fef0e")
    counts = report["counts"]
    previous = desk.last(BASE/"chapter.status.jsonl")
    current()
    if not previous or previous["state"]!="snapshot" or previous["counts"]!=counts:
        desk.record(BASE,"chapter","snapshot",counts)
    valid(desk.last(BASE/"chapter.status.jsonl")["counts"]==counts,"stale_aggregate")


if __name__=="__main__":
    safe(lambda:guarded("chapter-catalog",run))
