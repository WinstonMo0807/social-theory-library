"""Aggregate old and new traversal by proof and revision. No automatic publication."""
from collections import Counter
from pathlib import Path
import sys

from d2_continuous import BASE, ROOT, CATALOG, MODEL, FOLDER, guarded, safe, shelf, locked, key, freeze, valid, sha
from d2_continuous_notes import SEAL
from d2_verify import SNAPSHOTS
from d2_work import volume


def run(check,store,roles_seal):
    from catalog.services.retrieval import continuous_review as review
    items,statuses,current = shelf(check)
    prior = locked(ROOT/"chapter-catalog.json",CATALOG)
    data = locked(FOLDER/"plan.json",SEAL)
    replies = locked(FOLDER/"roles.json",roles_seal)
    valid(data["protocol"] == sha(Path(review.cr.__file__)) and data["model"] == MODEL
          and data["scope"] == CATALOG and replies["plan"] == SEAL, "protocol")
    leaves = store.get(SNAPSHOTS["leaves"])
    valid(key(leaves) == SNAPSHOTS["leaves"], "leaves")
    editions, keys = {}, set()
    totals, counts, labels = Counter(), Counter(), Counter()
    for n,item in enumerate(items,1):
        current()
        ed = item["edition"]
        entry = prior["editions"][ed]
        valid(all(entry["source"][k] == item[k] for k in ("work","edition","rev","revision","scope","access")),
              "stale_source")
        old = store.get(entry["ledger"])
        valid(key(old) == entry["ledger"], "stale_visits")
        ledger = old
        if str(n) in data["books"]:
            book,plan = volume(item,statuses,store,check,current)
            saved = data["books"][str(n)]
            outline = store.get(entry["atlas"])
            def fetch(k):
                check()
                answer = store.get(k)
                valid(key(answer) == replies["replies"][k] and k not in keys, "different_answer")
                keys.add(k)
                return answer
            rows,roles = review.assignments(book,plan,outline,saved,MODEL,fetch,check)
            ledger = review.ledger(book,plan,saved["run"],rows,roles,old,store.get(leaves["keys"][n-1]),check)
            flags = review.risks(rows,roles)
            detail = dict(index=n, ledger=key(ledger), risks=dict(flags), tags=key(roles), snapshot=book.snapshot,
                          old=entry["ledger"], added=ledger["counts"]["visited"]-old["counts"]["visited"])
            current()
            store.put(key(ledger),ledger)
            counts.update(roles=len(roles),overlap=saved["stats"]["windows"]-detail["added"],
                          cross=flags["physical_join"], bridges=flags["window_join"])
            labels.update(roles.values())
            editions[ed] = detail
            print(n,detail["added"],dict(flags),flush=True)
        totals.update(ledger["counts"])
    current()
    valid(keys == replies["replies"].keys() and len(editions) == 4 and
          len(items) == totals["books"] == 58 and totals["windows"] == 26417, "incomplete")
    report = dict(editions=editions, total=dict(totals), continuous=dict(counts), prior=CATALOG,
                  labels=dict(labels), plan=SEAL, replies=roles_seal, model=MODEL, state="review_only")
    print("ledger",freeze(FOLDER/"ledger.json",report),dict(totals),dict(counts),dict(labels),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("continuous-ledger",lambda c,s:run(c,s,sys.argv[1])))
