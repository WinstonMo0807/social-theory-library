"""Read the real shelf in a signed Mac candidate. All omissions here are in-memory simulations."""
from collections import Counter,defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from pressure_guard import TrialGuard

BASE=Path.home()/".local/share/stl/weknora-standard/d2-20261225"


def audit(monitor):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    import context_desk as desk
    import research_desk as app
    import voice_review as vr
    from catalog.services import academic_notebook
    from catalog.services.academic_reading import ensure,digest,authorized_volume
    from catalog.services.retrieval import report_wiki,speaker_index
    from compilation_status import request
    root=Path(os.environ["ST"]).resolve()
    ensure(root.name=="Resources" and root.parent.parent.suffix==".app","wrong_target")
    code={}
    for m in (desk,app,vr,academic_notebook,report_wiki,speaker_index):
        path=Path(m.__file__).resolve()
        ensure(path.is_relative_to(root),"unbundled")
        code[m.__name__]=sha256(path.read_bytes()).hexdigest()
    def check():
        monitor()
        if request(BASE)!="release":
            raise InterruptedError("operator")
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        ensure(cursor.fetchone()[0]=="on","read_only")
    users=get_user_model().objects.filter(is_active=True)
    reader=users.get(username="stl-test-reader")
    admin=users.get(username="stl-test-admin")
    desk.access(admin)
    guide=desk.artifact(desk.MANIFEST)
    report=desk.artifact(desk.PERSON_INDEX)
    plan=desk.artifact(vr.PAIRED)
    who,statuses,allowed=desk.authorized(admin,guide,[])
    terms=vr.MentionIndex(vr.vocabulary({v["work"] for v in allowed.values()}))
    ensure(terms.fingerprint==guide["lexicon"] and len(allowed)==58,"scope_drift")
    stats=Counter(editions=len(allowed))
    req=dict(context=True,role="person_across")
    try:
        app.serve(reader,req)
    except PermissionError:
        stats["reader_denied"]+=1
    else:
        raise ValueError("exposed_to_reader")
    started=time.monotonic()
    notes,rows=desk.report_notes(guide,allowed,terms,None,check)
    stats["compile_ms"]=round(1000*(time.monotonic()-started))
    raw={}
    for ed in allowed:
        check()
        for p in desk.artifact(report["books"][ed])["positions"]:
            if p["category"]=="report":
                raw[p["id"]]=p
    ensure(raw.keys()==rows.keys(),"lost_source")
    stats["blocks"]=len(rows)
    # Independent reference from the raw rows, recomputed after work selection or removal.
    def expected(keys):
        groups=defaultdict(set)
        for k in keys:
            p=raw[k]
            groups[p["identity"]].add(allowed[p["edition"]]["work"])
        return {k for k in keys if len(groups[raw[k]["identity"]])>=2}
    target=expected(raw)
    stats["cross"]=len(target)
    stats["subjects"]=len({raw[k]["identity"] for k in target})
    stats["negation"]=sum("negative" in p["frames"][0]["spans"] for p in raw.values())
    ensure((len(raw),len(target),stats["subjects"])==(98,35,5),"unexpected_shelf")
    # Re-open the two independent replies only via the offline replay. No user decisions.
    names=[v["term"] for v in terms.entries.values() if v["kind"]=="person"]
    tasks={}
    for idx,sample in enumerate(plan["samples"]):
        check()
        first=app.serve(admin,dict(voiceSample=True,paired=True,index=idx))
        if not first["saved"]:
            ensure(not any(first[k] for k in ("model","alternative","basis")),"premature_draft")
            stats["masked"]+=1
        if sample["position"] not in raw:
            continue
        p=raw[sample["position"]]
        book=authorized_volume(allowed[p["edition"]],statuses,check,raw_only=True)
        proof=book.evidence([(p["page"],p["start"],p["end"])])
        packet,shape=vr.sr.prepare(book,proof,names)
        ensure(proof["id"]==p["proof"],"wrong_book")
        task_count=0
        for arm in vr.choice.ARMS:
            vr.check_arm(plan,sample,arm,book,proof,packet,shape,names)
            linked=desk.artifact(sample["arms"][arm])["projection"]
            task=notes.review(book,p,linked)
            if task:
                tasks[task]=(p["id"],linked["records"][0]["id"],linked["output"]["unit"]["id"])
                task_count+=1
            else:
                stats["needs_context"]+=1
        basis=vr.shared_basis(guide,allowed,terms,sample,book,check)
        ensure(basis and basis["drafts"]==task_count and basis["block"]==notes.blocks[p["id"]]["id"],
               "different_basis")
        stats["replayed_locations"]+=1
        del book
    graph,initial=notes.view()
    stats["review_tasks"]=len(tasks)
    ensure(set(initial)==raw.keys() and notes.view(across=True)[1].keys()==target
           and stats["replayed_locations"]==12 and len(tasks)+stats["needs_context"]==24
           and not graph.collection(kind="reading_lead") and all(t in graph.nodes for t in tasks),
           "draft_affected_recall")
    print("bound",len(initial),"tasks",len(tasks),flush=True)
    for task,(k,reply,claim) in tasks.items():
        check()
        for uid in (reply,claim,*[r["id"] for r in graph.backlinks(claim) if r["kind"]=="wiki_block"]):
            after,sources=notes.view(withdrawn=[uid])
            ensure(sources==initial and tasks.keys()-after.nodes.keys()=={task} and
                   graph.nodes.keys()-after.nodes.keys()==graph.affected([uid]),"draft_cascade")
            stats["draft_withdrawals"]+=1
    affected=set()
    for k,p in raw.items():
        check()
        refs=speaker_index.dependencies(p)|{initial[k]["block"]}
        for ref in refs:
            after,found=notes.view(withdrawn=[ref])
            removed={j for j,x in raw.items() if ref in speaker_index.dependencies(x) or initial[j]["block"]==ref}
            ensure(raw.keys()-found.keys()==removed and
                   graph.nodes.keys()-after.nodes.keys()==graph.affected([ref]),"wrong_cascade")
            ensure(all(task not in after.nodes for task,(j,_,_) in tasks.items() if j in removed),
                   "orphaned_draft")
            affected.update(removed)
            stats["simulated_withdrawals"]+=1
        across=notes.view(across=True,withdrawn=[p["proof"]])[1]
        wanted=expected({j for j,x in raw.items() if p["proof"] not in speaker_index.dependencies(x)})
        ensure(across.keys()==wanted,"stale_cross_book")
        stats["cross_checks"]+=1
        stats["lost_last_other_work"]+=bool(target-wanted-{k})
    restored,renewed=notes.view()
    ensure(affected==raw.keys() and restored.nodes==graph.nodes and renewed==initial,
           "failed_restore")
    stats["restored"]=len(affected)
    for work in sorted({allowed[p["edition"]]["work"] for p in raw.values()}):
        check()
        kept={ed:item for ed,item in allowed.items() if item["work"]!=work}
        keep={k for k,p in raw.items() if p["edition"] in kept}
        revoked={raw[k]["proof"] for k in raw.keys()-keep}
        wanted=expected(keep)
        reduced,ordinary=notes.view(withdrawn=revoked)
        cross=notes.view(across=True,withdrawn=revoked)[1]
        ensure(ordinary.keys()==keep and cross.keys()==wanted and
               graph.nodes.keys()-reduced.nodes.keys()==graph.affected(revoked),"whole_work_cascade")
        # Independently narrow the authorized revision set before opening the positions.
        directory={}
        visible={row[-1]["id"]:row[-1]["excerpt"] for row in
                 desk.cross_reports(guide,kept,terms,None,check,directory,"")}
        ensure(visible==cross and sum(c["report"] for c in directory.values())==len(wanted),
               "postfilter_or_hidden_backlink")
        stats["removed_works"]+=1
        stats["remaining_single_book"]+=len(target.intersection(keep)-wanted)
        stats["lost_cross_work"]+=bool(target.intersection(keep)-wanted)
    ensure(stats["lost_cross_work"]>0 and notes.view(across=True)[1].keys()==target,
           "missing_last_work_control")
    latencies=[]
    def pages(**params):
        body=dict(req,**params)
        collected={}
        while True:
            check()
            start=time.monotonic()
            page=app.serve(admin,body)
            latencies.append(round((time.monotonic()-start)*1000,2))
            for hit in page["hits"]:
                key=hit["id"]
                ensure(key not in collected and hit["report"]["block"]==initial[key]["block"] and
                       hit["report"]["fields"]==initial[key]["fields"] and
                       hit["report"]["fields"]["proposition"] in hit["info"] and
                       bool(hit["url"])!=bool(hit["pageTarget"]),"missing_evidence")
                collected[key]=hit["report"]
            cur=page["cursor"]
            if not cur:
                for key,entry in collected.items():
                    linked=[raw[k] for k in collected if raw[k]["identity"]==raw[key]["identity"]]
                    ensure(len(linked)==entry["locations"] and
                           len({allowed[p["edition"]]["work"] for p in linked})==entry["works"],"stale_counts")
                return set(collected)
            ensure(page["hits"],"stalled_cursor")
            body.update(stamp=page["stamp"],cursor=[cur["ordinal"],cur["edition"]])
    ensure(pages()==target,"wrong_cross_view")
    for person in sorted({raw[k]["identity"] for k in target}):
        ids={k for k in target if raw[k]["identity"]==person}
        name=terms.entries[raw[min(ids)]["term"]]["term"]
        ensure(pages(query=name,expand=True)==ids,"wrong_subject")
        stats["subjects_checked"]+=1
    editions=sorted({raw[k]["edition"] for k in ids})
    selected=editions[:2]
    wanted=expected({k for k,p in raw.items() if p["edition"] in selected})
    ensure(not pages(editions=selected[:1]) and wanted and pages(editions=selected)==wanted,"selection")
    phrase=initial[min(target)]["fields"]["proposition"][:15]
    matches=expected({k for k in raw if phrase in initial[k]["fields"]["proposition"]})
    ensure(pages(personText=phrase)==matches,"phrase_not_applied")
    shared=defaultdict(set)
    for k in sorted(target):
        text=initial[k]["fields"]["proposition"]
        for length in (2,3,4,5):
            for i in range(len(text)-length+1):
                if text[i:i+length].isalpha():
                    shared[text[i:i+length]].add(k)
    term=max((t for t,hits in shared.items() if len(hits)>1 and expected(hits)),key=lambda t:(len(t),t))
    positive=expected(shared[term])
    ensure(positive and pages(personText=term)==positive,"missing_in_scope_phrase")
    stats["matched_phrase_positions"]=len(positive)
    stats["restricted_phrase_positions"]=len(matches)
    stats["pages"]=len(latencies)
    ensure(desk.authorized(admin,guide,[])==(who,statuses,allowed) and
           vr.MentionIndex(vr.vocabulary({v["work"] for v in allowed.values()})).fingerprint==terms.fingerprint,
           "lost_access")
    desk.access(admin)
    check()
    return dict(stats=dict(stats),timings_ms=latencies,code=code,audit=sha256(Path(__file__).read_bytes()).hexdigest(),
                guide=desk.MANIFEST,plan=vr.PAIRED,
                raw=desk.PERSON_INDEX,judgments=0,publication=False,model_calls=0)


if __name__=="__main__":
    os.umask(0o077)
    with TrialGuard(BASE,"report-bundle") as guard:
        result=audit(guard.check)
    data=json.dumps(result,sort_keys=True).encode()
    key=sha256(data).hexdigest()
    with (BASE/("report-bundle-"+key+".json")).open("xb") as out:
        out.write(data)
    print(key,result["stats"],result["timings_ms"])
