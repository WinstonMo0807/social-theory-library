"""Read-only rehearsal against authentic older D drafts. Never save, re-label or grade them."""
from collections import Counter
import os
import time

from d2_compare import OLD,V1,sha
from d2_exam import freeze
from d2_inventory import read_locked
from d2_work import shelf,BASE,desk,TrialGuard


def preview_legacy(check):
    items,access,scope=shelf(check)
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog import models as m
    from catalog.services.academic_reading import authorized_volume,ensure,digest
    from catalog.services.academic_review import preview
    from catalog.services.retrieval.theory_compiler import VERSION,identity,compact,ROLES,VOICES
    from theory_jobs import Archive,verify_cards
    actor=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    def snapshot():
        scope()
        with connection.cursor() as c:
            c.execute("SHOW transaction_read_only")
            ensure(c.fetchone()[0]=="on","not_readonly")
        return [model.objects.count() for model in (m.ChangeSet,m.ChangeItem,m.Assertion,
                m.KnowledgePage,m.KnowledgeBlockDependency,m.EvidenceAnchor)]
    before=snapshot()
    archive=Archive(OLD/"artifacts")
    sealed=read_locked(OLD/"four-seal.json",V1)
    def load(name):
        path=OLD/name
        return read_locked(path,sealed[str(path)])
    packets=load("corpus.json")
    pages=load("pages.json")
    from deep_read import SHA
    ensure(packets["scope"]==pages["scope"]==SHA,"scope")
    counts=Counter()
    identities=[]
    for item,k,p in zip(items,packets["keys"],pages["keys"],strict=True):
        scope()
        source=archive.get(k)
        page=archive.get(p)
        ensure(source["edition"]==item and page["source"]==identity(source)
               and page["state"]=="machine_draft" and page["policy"]==VERSION
               and page["revision"]==item["revision"] and page["edition"]==item["edition"]
               and page["version"]==identity({k:v for k,v in page.items() if k!="version"}),"draft_changed")
        selected={c["id"]:c for c in source["cards"][:8]}
        verify_cards([dict(source,cards=[selected[e["ref"]] for e in page["entries"]])],access,check)
        book=authorized_volume(item,access,check,raw_only=True)
        revision=m.DocumentRevision.objects.select_related("asset__edition").get(pk=item["rev"])
        for row in page["entries"]:
            check()
            ensure(row["state"]=="machine_draft" and row["attribution"]=="unreviewed"
                   and row["voice"] in VOICES and row["role"] in ROLES,"not_legacy_machine")
            c=selected[row["ref"]]
            proof=book.evidence([(c["page"],c["offset"],c["end"])])
            original,=book.verify(proof)
            ensure(original==c["exact"] and digest(original)==c["check"] and row["term"] in compact(original),
                   "unbound_legacy")
            # No historical evidence-role annotation exists. Context is the only defensible default.
            unit=dict(id=row["id"],statement=row["text"],term=row["term"],kind=row["role"],question=page["title"],
                voice=row["voice"],speaker="",scope="",stance="未明",facets=[],state="machine_candidate",
                review_flags=["历史抽样","证据作用待核"],evidence=[dict(role="context",ref=proof)])
            first=preview(book,revision,actor,unit,protocol=VERSION,input_key=page["version"],model=page["model"])
            request,proposals=first
            ensure(proposals[1]["dependencies"]==[proposals[0]["id"]] and proposals[0]["payload"]["expression"]=="paraphrase"
                   and "attribution_id" not in proposals[0]["payload"],"identity")
            identities.append(str(request))
            payload=proposals[0]["payload"]
            usages=payload["social_context"]["usages"]
            ensure(all(form["term"] in original for form in usages),"unattested_term")
            for loc in payload["academic_source"]["term_locations"]:
                piece=book.pages[loc["page"]-1].text[loc["start"]:loc["end"]]
                ensure(compact(piece)==row["term"] and any(u["term"]==piece for u in usages),"wrong_offset")
            counts.update(articles=1,patches=1,anchored_terms=int(bool(usages)),
                          contiguous=int(row["term"] in original),spaced_only=int(row["term"] not in original and bool(usages)),
                          within_line_break=int(row["term"] not in original and any("\n" in u["term"] for u in usages)))
        counts.update(editions=1)
        scope()
        time.sleep(.12)
    ensure(len(set(identities))==len(identities)==116 and counts["editions"]==58,"missing")
    ensure(before==snapshot(),"concurrent_change")
    data=dict(counts=counts,legacy_policy=VERSION,input=V1,identity=digest(identities),
              db="read_only",written=0)
    print(data,freeze(BASE/"legacy-review-v2.json",data))


if __name__=="__main__":
    os.umask(0o077)
    desk.verify_directory(BASE)
    with TrialGuard(BASE,"d2-legacy-preview") as monitor:
        def guard():
            monitor.check()
            if desk.request(BASE)!="release":
                raise InterruptedError("operator")
        preview_legacy(guard)
