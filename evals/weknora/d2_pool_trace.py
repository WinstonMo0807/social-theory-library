"""Post-opening pool attrition. Replay the recorded branches, never execute another search."""
from collections import Counter
from d2_dense import BATCHES,locked
from d2_discourse_plan import guarded
from d2_prefix import safe
from d2_unseen import BASE,ST,shelf,key,valid,freeze,sha
from d2_unseen_score import contains

STUDIES={**BATCHES,"paired-source-3":"bfde54c307380c5dd599e1ca7d2adf8a09e4ce4e51b7141addf3b7d5fdcfb292"}


def trace(row,target):
    from catalog.services.retrieval.ranking import fuse
    def records(k):
        return [dict(id=d,locator=dict(document_revision_id=row["refs"][d]["revision"],
                                      segments=row["refs"][d]["segments"])) for d in row["ids"][k]]
    ordered=[x["id"] for x in fuse(records("patched"),records("dense"))]
    ids=row["ids"]
    def rank(branch):
        return next((i for i,d in enumerate(branch,1) if contains(row["refs"][d],target)),None)
    pool=ids["W_pool"]
    exact=(ordered[:32]==pool)
    old=rank(pool)
    later=rank(ids["D_pool"])
    dense=rank(ids["dense"])
    lexical=rank(ids["patched"])
    missed=None
    if old is None:
        if not exact:
            missed="not_reproduced"
        elif lexical is None and dense is None:
            missed="no_candidate"
        elif dense and dense<=32 and lexical is None:
            missed="dense_inside_32"
        elif lexical and lexical<=32 and dense is None:
            missed="keyword_inside_32"
        else:
            missed="beyond_32"
    return dict(same=exact,missing=missed,dense=dense,keyword=lexical,fused=rank(ordered) if exact else None,
                promoted=bool(later and not old),displaced=bool(old and not later))


def report(check,store):
    items,statuses,current=shelf(check)
    from catalog.services.academic_reading import authorized_volume
    allowed={v["edition"]:v for v in items}
    out={}
    for folder,sig in STUDIES.items():
        def read(name,expected):
            return locked(BASE/folder/(name+".json"),expected)
        score=read("scores",sig)
        entries=read("results",score["results"])["entries"]
        seal=read("seal",score["seal"])
        pairs=read("pairs",seal["pairs"])
        origins=read("origins",read("plan",seal["plan"])["answers"])
        for kind in ("quote","question"):
            stats=Counter()
            losses=[]
            for i,(uid,pair) in enumerate(pairs.items()):
                check()
                if i%4==0:
                    current()
                ref=origins[uid]["passage"]
                item=allowed[ref["edition"]]
                authorized_volume(item,statuses,check,raw_only=True).verify(ref)
                handle,stamp=entries[pair[kind]]
                row=store.get(handle)
                valid(key(row)==stamp and row["seal"]==score["seal"] and row["query"]==pair[kind],"row")
                details=trace(row,ref)
                c=score["details"][uid][kind]["C"]
                valid(bool(c["pool"])==(details["missing"] is None),"invalid score")
                stats.update(replayed=details["same"],extra=details["promoted"],displaced=details["displaced"])
                if details["missing"]:
                    stats[details["missing"]]+=1
                    losses.append([details[k] for k in ("keyword","dense","fused")])
            out[folder+"-"+kind]=[dict(stats),losses]
    current()
    data=dict(studies=STUDIES,ranking=sha(ST/"api/catalog/services/retrieval/ranking.py"),
              budget=sha(ST/"api/catalog/services/retrieval/budget.py"),report=out)
    print(freeze(BASE/"pool-trace-1.json",data),out)


if __name__=="__main__":
    safe(lambda:guarded("pool-trace",report))
