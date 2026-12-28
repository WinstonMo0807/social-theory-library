"""Replay only the impact field, using two real page transitions and a simulated final revision.

Do not open reader projects, store quotations, change any records or follow simulated URLs.
"""
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from d2_work import shelf
from resource_cycle import inactive
from scholar.edition_trial import StrictProbe, key, session, sha, valid

PRIOR = "b580c84c5d7a4b7b9ee52e7f84e0eb8c7f712bc39347663cf72fe54284843890"


def work(check,store):
    from django.db import connection
    from catalog import models as m
    from catalog.services.knowledge_sources import digest
    from catalog.services.research import correction_chain as chain
    from reading import research_corrections as review

    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        valid(c.fetchone()[0]=="on" and inactive(),"readonly")
    prior=PRIOR
    receipt=store.get(prior)
    valid(key(receipt)==prior,"prior")
    import d2_research_corrections
    from catalog.services.retrieval import citation_changes
    from reading import research, research_replay, research_source_review, research_views
    paths = [Path(m.__file__) for m in (d2_research_corrections, research, review, research_source_review,
                                        research_replay, research_views, citation_changes)]
    valid(receipt["code"]=={p.name:sha(p) for p in paths},"prior_code")
    items,access,fresh=shelf(check)
    stats=Counter()
    for row in m.PageTextRevision.objects.filter(applied_asset_id__in=[v["asset"] for v in items],
            confirmed=True,review_only=False,applied_at__isnull=False).order_by("pk"):
        check()
        ed=row.asset.edition
        source=(ed.work_id,ed.pk,row.asset_id,row.document_revision_id)
        path=chain.documents(source,access)
        n=row.page_index
        old,mid=chain.page(source,path,n)
        valid(len(path.steps)==1 and (old,mid)==(row.original_text,row.text) and old!=mid,"wrong_adoption")
        valid("〖仅供回放〗" not in old and "〖" not in old,"demo_marker")
        end=old+"〖仅供回放〗"
        edits=review.changes(old,mid)
        net=review.changes(old,end)
        valid(len(net)==1 and net[0].before==(len(old),len(old)),"suffix_not_isolated")
        document=SimpleNamespace(asset="simulation",revision="simulation",steps=[*path.steps,SimpleNamespace(page=n)])
        def probe(a,b,expected):
            ref=dict(document_revision_id=str(source[-1]),content_hash=digest(old),pdf_page=n,selection_start=a,selection_end=b)
            result=review._part(ref,document,(old,end,net,edits))
            baseline=review._part(ref,document,(old,end,net,()))
            valid(result["impact"]==expected and baseline["impact"]=="context_changed"
                and result["intersecting_changes"]==0 and result["selection_verified"] is False
                and dict(result,impact="context_changed")==baseline,"wrong_result")
            stats[expected]+=1
        for delta in edits:
            a,b=delta.before
            if a==b:
                a,b=max(0,a-1),min(len(old),b+1)
            valid(delta.touches(a,b),"edge")
            probe(a,b,"page_needs_review")
        fixed=0
        for a in range(0,len(old)-8,8):
            if not any(e.touches(a,a+8) for e in edits):
                probe(a,a+8,"context_changed")
                fixed+=1
                if fixed==10:break
        stats["events"]+=1
        valid(chain.documents(source,access)==path,"moved")
        fresh()
    fresh()
    valid(inactive() and stats["events"]==receipt["counts"]["events"] and stats["page_needs_review"]==receipt["counts"]["differences"],"incomplete")
    report=dict(kind="simulated_restoration_with_end_marker",counts=dict(stats),prior=prior,
                program=sha(Path(review.__file__)),chain=sha(Path(chain.__file__)),production=False,private_projects=False)
    tag=key(report)
    store.put(tag,report)
    valid(store.get(tag)==report,"changed")
    print("control",tag,dict(stats))


if __name__=="__main__":
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("retained-correction-control",False,work))
