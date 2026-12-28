"""Paired operator calls for every nonempty fourth-study quotation question.

Alternate the two execution orders. The reference path uses full authorized
volumes. Simulate availability only; never load or append a person's judgments.
"""
from collections import Counter, defaultdict
from contextlib import nullcontext
import os
from pathlib import Path
import sys
from time import monotonic
from unittest.mock import patch

from books.shelf_session import scheduled_pause
from contexts import preflight, session
from d2_discourse_plan import key, sha, valid
from d2_four import summary
from scholar.verify_desk import packaged
from maintenance.question_pairs import APP


def example(indices,queue):
    def cross(i):
        return len(set(n for n,_,_ in queue[i][1]["segments"]))
    i = max(indices,key=cross)
    if len(indices)==1:
        return [i]
    j = max((n for n in indices if n!=i),key=lambda n: (
        cross(n),queue[n][1]["edition"]==queue[i][1]["edition"]))
    return [i,j]


def run(check,store,study,folder):
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services import academic_reading
    from catalog.services.research import selection_readings

    root = Path(os.environ.get("QUALIFIER_PACKAGE", APP)).resolve()
    sys.path.insert(0,str(root))
    import blind_review as panel
    import research_desk as ui
    valid(all(Path(m.__file__).resolve().parent==root for m in (panel,ui)),"different_app")
    if root!=APP:
        valid(root.name=="Resources" and root.parent.parent.suffix==".app" and
              all((root/f).read_bytes()==(APP/f).read_bytes()
                  for f in ("blind_review.py","research_desk.py")),"different_adapter")
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0]=="on","not_read_only")
    def watch():
        check()
        if scheduled_pause() or not preflight.continuity():
            raise InterruptedError("foreground")
    watch()
    admin=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    groups={}
    stamp,queue,scope=panel.select_queue(study,panel.access_for(panel.citation_reader(admin)),groups=groups)
    valid(stamp==panel.SCHOLAR_THEORY_READING and len(scope)==58 and len(queue)==len(groups)==189,
          "wrong_queue")
    by_question=defaultdict(list)
    for i,(_,c) in enumerate(queue):
        by_question[groups[c["id"]]].append(i)
    valid(len(by_question)==26,"different_study")
    targets = [example(indices,queue) for indices in by_question.values()]
    available=set()
    def progress(path,review,ids,*,latest):
        valid(stamp==review and set(ids)==groups.keys(),"wrong_queue")
        for uid in available:
            latest[uid]=dict(role="context",**dict.fromkeys(panel.CHECKS,False))
        return set(available)
    totals=Counter()
    observed=Counter()
    full,partial=academic_reading.authorized_volume,selection_readings._read_pages
    def original(*args,**kwargs):
        volume=full(*args,**kwargs)
        observed.update(full_pages=len(volume.pages),full_books=1)
        return volume
    def needed(item,statuses,numbers,guard):
        volume=partial(item,statuses,numbers,guard)
        valid(set(volume.pages.by_number)==numbers,"wrong_pages")
        observed.update(sparse_pages=len(numbers),sparse_books=1)
        return volume
    times=defaultdict(list)
    measured=[]
    with patch.object(panel,"last",return_value={}),patch.object(panel,"progress",progress),\
            patch.object(panel,"append",side_effect=AssertionError("no_write")),\
            patch.object(academic_reading,"authorized_volume",original),\
            patch.object(selection_readings,"_read_pages",needed):
        for n,choices in enumerate(targets):
            watch()
            available.clear()
            selected = [queue[i][1] for i in choices]
            available.update(c["id"] for c in selected)
            request=dict(op="researchDesk",blind=True,study=study,byQuestion=True,index=choices[0])
            if len(choices)>1:
                request.update(peer=dict(base=selected[0]["id"],index=choices[1],id=selected[1]["id"]))
            addresses = {(c["edition"],p) for c in selected for p,_,_ in c["segments"]}
            books = {ed for ed,_ in addresses}
            answers,points={},{}
            for mode in (("sparse","full") if n%2 else ("full","sparse")):
                watch()
                observed.clear()
                with (nullcontext() if mode=="sparse" else patch.object(panel,"question_pages",return_value={})):
                    t=monotonic()
                    answers[mode]=ui.serve(admin,request)
                    points[mode]=round((monotonic()-t)*1000,3)
                times[mode].append(points[mode])
                if mode=="sparse":
                    valid(observed==Counter(sparse_pages=len(addresses),sparse_books=len(books)),
                          "sparse_read_mismatch")
                else:
                    valid(observed["full_books"]==len(selected) and not observed["sparse_books"],
                          "full_read_mismatch")
                totals.update(observed)
            valid(answers["sparse"]==answers["full"],"changed_reply")
            for c,f in zip(selected,("self","peer")):
                output=answers["sparse"] if f=="self" else answers["sparse"][f]
                valid(output["id"]==c["id"] and output["pages"]==list(dict.fromkeys(
                      s[0] for s in c["segments"])) and output["exact"],"missing_original")
                totals.update(positions=1,cross_page=int(len(output["pages"])>1),
                              three_pages=int(len(output["pages"])==3))
            totals.update(questions=1,paired=int(len(choices)>1),faster=int(points["sparse"]<points["full"]))
            measured.append(points)
            if not (n+1)%4:
                print("paired checks",n+1,flush=True)
    watch()
    valid(totals["paired"]==22 and totals["positions"]==48 and totals["cross_page"]==9 and
          totals["three_pages"]==1,"missing_crossing")
    report=dict(counts=dict(totals),sample_ms={k:summary(v) for k,v in times.items()},
                times=measured,study=stamp,published=False,decisions=None,simulated_progress=True,
                code=[sha(Path(p)) for p in (__file__,panel.__file__,ui.__file__,
                      academic_reading.__file__,selection_readings.__file__)])
    print("measured",key(report),report["sample_ms"])
    return report


if __name__=="__main__":
    preflight.main(False)
    session.safe(lambda:packaged("scholar_theory_reading",exercise=run))
