"""Investigate repeated neighbours. Never overwrite a review receipt or change production ranking."""
from argparse import ArgumentParser
from collections import Counter
from math import comb, sqrt
from pathlib import Path

import d2_chapter_passages as audit
from d2_chapter_passages import bp, OUT, BASE, desk, key, guarded, safe, valid, sha


def centered(vectors):
    from catalog.services.retrieval.chapter_passages import _unit
    points={k:_unit(v) for k,v in vectors.items()}
    mean=[sum(col)/len(points) for col in zip(*points.values(),strict=True)]
    norm=sqrt(sum(x*x for x in mean))
    if any(sum((v[i]-m)**2 for i,m in enumerate(mean))<1e-16 for v in points.values()):
        return None,norm
    return {k:[v[i]-m for i,m in enumerate(mean)] for k,v in points.items()},norm


def diagnostics(check,store,stamp):
    from readonly import g
    from catalog.services.retrieval import chapter_passages as cp
    from catalog.services.retrieval.compiled_evidence import identity
    from django.contrib.auth import get_user_model
    import chapter_thread_desk as ui

    log=desk.last(BASE/OUT)
    src=ui.artifact(stamp)
    head,inputs=ui.current()
    receipt,live,lex=inputs
    docs,items,statuses,scope=bp.inputs(check,store)
    admin=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    manifest=ui.read("discourse-1/chapter-catalog.json",ui.MANIFEST)["editions"]
    valid(log["checkpoint"]==stamp and log["threads"]==src["inputs"]["threads"]==head["checkpoint"]
          and sha(Path(audit.__file__))==src["inputs"]["code"][-1] and
          src["inputs"]["model"]==g.config_snapshot["embedding_artifact"],"stale_control")
    signature=key([stamp,sha(Path(__file__)),src["inputs"]])
    entries=[]
    totals=Counter()
    for it in items:
        ed=it["edition"]
        if ed not in src["books"]:
            continue
        def fresh():
            scope()
            access,books=ui.allowed(ui.current_operator(admin),manifest,[ed])
            valid(desk.last(BASE/OUT)==log and desk.last(BASE/audit.RECEIPTS)==head and
                  all(books[ed][k]==it[k] for k in books[ed]) and it["access"] in access,"changed_scope")
        fresh()
        book=ui.authorized_volume(it,statuses,check)
        queue=ui.artifact(live[3]["index"][ed]["queue"])
        atlas=ui.artifact(queue["atlas"])
        ledger=ui.artifact(live[4]["books"][ed])
        records=ui.ui.rebuild(book,manifest[ed],live,check)[0] if ed in live[2]["books"] else []
        plan=book.plan(check,780)
        pointer=docs["books"][ed]
        bundle=store.get(pointer["key"])
        valid(identity(bundle)==pointer["body"] and bp.plans.snapshot(g,it)==bundle["info"]
              and book.snapshot==ui.artifact(*receipt["books"][ed])["snapshot"],"moved")
        for root,pair in src["books"][ed].items():
            fresh()
            saved=ui.artifact(*pair)
            t=ui.ct.assemble(book,plan,atlas,queue,ledger,int(root),records,ui.artifact,lex,check)
            valid(t.seal==saved["thread"],"new_reading")
            if not saved["comparison"]:
                totals.update(no_reference_groups=1)
                continue
            def compute():
                windows=cp.intervals(book,t,atlas,saved["windows"])
                vectors={}
                for i in range(0,len(windows),bp.WIDTH):
                    fresh()
                    group=saved["windows"][i:i+bp.WIDTH]
                    valid(bp.plans.rows(g,it,book,bundle["info"],check,group)==group,"moved_window")
                    vectors.update((w[0],v) for w,v in zip(group,bp.vectors(g,it,group),strict=True))
                fresh()
                rec=cp.propose(book,t,windows,vectors,saved["model"],lex,check)
                valid(rec==saved,"different_candidates")
                shifted,norm=centered(vectors)
                stats=Counter(mean_norm=round(norm,5), windows=len(windows),
                              distinct=len({key(v) for v in vectors.values()}))
                uniform=sum(1-comb(n-m,min(n,cp.LIMIT))/comb(n,min(n,cp.LIMIT))
                            for _,n,m,_,_ in saved["comparison"])
                stats.update(expected_random_top3=round(uniform,4))
                for label,vs in (("raw",vectors),("centered",shifted)):
                    if not vs:
                        stats.update(degenerate=1)
                        continue
                    # Each physical source window gets one equal vote. Repeated proposals
                    # and different original sentences in the same window do not add votes.
                    first=Counter()
                    for j,(k,pos) in enumerate(windows.items()):
                        if not j%16:
                            check()
                        source=cp._unit(vs[k])
                        def match(pair):
                            return sum(a*b for a,b in zip(source,cp._unit(pair[1]),strict=True))
                        others=[(u,v) for u,v in vs.items() if windows[u]["run"]!=pos["run"]]
                        if others:
                            first[max(others,key=match)[0]]+=1
                    stats[label+"_first_targets"]=len(first)
                    stats[label+"_max_reuse"]=max(first.values(),default=0)
                counterpart=None
                if shifted:
                    counterpart=cp.propose(book,t,windows,shifted,saved["model"],lex,check)
                    pairs=counterpart["comparison"]
                    valid([v[:3]+[v[4]] for v in pairs]==[v[:3]+[v[4]] for v in saved["comparison"]],"different_task")
                    for (_,_,_,r,b),(_,_,_,c,_) in zip(saved["comparison"],pairs,strict=True):
                        stats.update(scored=1,raw3=int(r<=3),lexical3=int(b<=3),centered3=int(c<=3),
                                     extra_raw=int(b>3>=r),extra_centered=int(b>3>=c))
                return dict(stats=dict(stats),baseline=pair,contrast=counterpart)
            handle=key([signature,pair])
            result=store.step("passage-control",handle,compute,fresh)
            valid(result["baseline"]==pair,"different_baseline")
            print(result["stats"],flush=True)
            totals.update({k:v for k,v in result["stats"].items() if k not in
                          {"mean_norm","raw_max_reuse","centered_max_reuse"}})
            entries.append([handle,key(result)])
    scope()
    valid(ui.current()[0]==head and ui.current()[1] and desk.last(BASE/OUT)==log,"stale")
    result=dict(signature=signature,entries=entries,stats=dict(totals),state="diagnostic_only")
    store.put(key(result),result)
    print(key(result),dict(totals),flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("stamp")
    options=cli.parse_args()
    safe(lambda:guarded("passage-control",lambda check,store:diagnostics(check,store,options.stamp)))
