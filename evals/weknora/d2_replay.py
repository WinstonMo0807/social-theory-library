"""Recheck a historical pool-loss bug, never compute a new blind quality score."""
import hashlib
import json
import os
from collections import Counter
from deep_read import ROOT, BASE, SHA, SHELF
from pressure_guard import TrialGuard

def replay(check):
    from readonly import g
    from research_tasks import check_scope
    from matched_shelf import verified
    from catalog.services.retrieval.academic_rank import protected_candidates
    from catalog.services.academic_reading import ensure, digest
    from catalog.services.semantic_search import viewer_access_statuses
    from theory_jobs import Archive
    public=viewer_access_statuses(authenticated=True)
    archive=ROOT/"theory-wiki-20261224"
    raw=SHELF.read_bytes()
    ensure(hashlib.sha256(raw).hexdigest()==SHA, "shelf_changed")
    shelf=json.loads(raw)
    items=shelf["items"]
    allowed={item["edition"]:item for item in items}
    check_scope(g,public,items)
    stats=Counter()
    with Archive(BASE/"artifacts") as store:
        for name,seal in [("runs","completion"),("again","again-done")]:
            check()
            data=(archive/(name+".jsonl")).read_bytes()
            completion=json.loads((archive/(seal+".json")).read_bytes())
            ensure(hashlib.sha256(data).hexdigest()==completion["hash"],"changed_history")
            rows=list(map(json.loads,data.splitlines()))
            ensure(len(rows)==completion["count"] and len({q["key"] for q in rows})==len(rows),"incomplete")
            for row in rows:
                check()
                ensure(row["seal"]==completion["seal"],"unsealed")
                prior,aux=row["ids"]["W_pool"],row["entered"]
                verified_refs=verified(g,prior+aux,public,allowed,check)
                ensure(all(v==row["refs"][k] for k,v in verified_refs.items()),"changed_sources")
                def originals(keys):
                    return [dict(id=k,locator=dict(segments=verified_refs[k]["segments"],
                        document_revision_id=verified_refs[k]["revision"])) for k in keys]
                current=protected_candidates(originals(prior),originals(aux))
                kept=[r["id"] for r in current["pool"]]
                ensure(kept[:len(prior)]==prior,"lost_primary")
                first=row["arms"]["C"][0]
                stats.update(questions=1,former_loss=int(first in row["displaced"]),
                             retained=int(first in kept),first_in_pool=int(first in prior),
                             references=len(verified_refs),lost=len(set(prior)-set(kept)),
                             additional_reading=len(current["context"]))
            check_scope(g,public,items)
        report=dict(kind="admission_only",generation=str(g.pk),scope=SHA,results=dict(stats))
        store.put(digest(report),report)
        print(dict(**stats,receipt=digest(report)))

if __name__=="__main__":
    os.umask(0o077)
    with TrialGuard(BASE,"historical-admission") as monitor:
        replay(monitor.check)
