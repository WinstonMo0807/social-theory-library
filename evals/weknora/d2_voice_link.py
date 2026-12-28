"""Reopen named trials without inference. Bind private comparisons to the archived replies."""
from collections import Counter
from hashlib import sha256
import os
from pathlib import Path

from d2_work import BASE, TrialGuard, desk, shelf
from d2_voice_control import protection
from d2_voice_books import verify_note

NAMED="843bdbedb279fabc6f0c1bfe2247bb67cd3a013b687bf6d11c7cd27cde863846"


def replay(check):
    items,access,scope=shelf(check)
    import context_desk as desk
    from catalog.services.academic_reading import digest,ensure,authorized_volume
    from catalog.services.academic_links import vocabulary,MentionIndex
    from catalog.services.retrieval import source_reading as sr,speech_links as links
    from django.contrib.auth import get_user_model
    from theory_jobs import Archive
    from voice_review import PLAN,REPORT
    from reading.academic_reference import research_reference
    admin=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    guide=desk.artifact(desk.MANIFEST)
    original=desk.artifact(PLAN)
    results=desk.artifact(NAMED)
    trial=desk.artifact(results["plan"])
    works={r["work"] for r in items}
    terms=MentionIndex(vocabulary(works))
    people=[e["term"] for e in terms.entries.values() if e["kind"]=="person"]
    ensure(trial["previous"]==REPORT and trial["speech"]==desk.SPEECH and trial["model"]==original["model"]
           and not results["pending"] and len(results["results"])==8 and terms.fingerprint==guide["lexicon"]
           and original["rules"]==sha256(Path(sr.__file__).read_bytes()).hexdigest(),"stale_trial")
    samples,records=[],[]
    counts=Counter()
    for row,out in zip(trial["locations"],results["results"],strict=True):
        scope()
        ed=row["edition"]
        admin.refresh_from_db()
        desk.access(admin)
        desk.authorized(admin,guide,[ed])
        item=next(i for i in items if i["edition"]==ed)
        book=authorized_volume(item,access,check,raw_only=True)
        page=book.pages[row["page"]-1]
        a,b=row["start"],row["end"]
        proof=book.evidence([(page.number,a,b)])
        key=row["input"]
        ensure(proof["id"]==row["proof"] and out["key"]==key,"incorrect_target")
        snapshot=guide["books"][ed]
        parsed=desk.artifact(snapshot["key"],snapshot["body"])
        match,=[r for n,uid,s,r in desk.ctx.browse(parsed["pages"],"term",None,check)
                if n==page.number and uid==page.key and s==page.checksum and r[:2]==[a,b]]
        desk.ctx.verify_row(page.text,match,terms.entries)
        samples.append(dict(edition=ed,page=page.number,uid=page.key,checksum=page.checksum,row=match))
        packet,_=sr.prepare(book,proof,people)
        raw=desk.artifact(key,out["reply"])
        projection=links.bind(book,proof,packet,raw,original["model"],key,people)
        unit=projection["output"]
        validate=verify_note(book,unit,proof,admin)
        candidate,=links.reviews(book,projection)
        ensure(candidate["spans"]["speaker"]==row["speaker"] and not candidate["confirmed"],"bad_binding")
        counts[candidate["comparison"]]+=1
        target,=book.verify(projection["proofs"][row["speaker"]])
        counts["spelling_in_statement"]+=int(target in raw["statement"])
        before=digest(projection)
        for ref,p in projection["proofs"].items():
            check()
            current=research_reference(admin,book,p)
            ensure(current["proof"]==ref and current["source_status"]=="available","stale_reference")
            ensure(not links.reviews(book,projection,withdrawn=[ref]),"unretracted_comparison")
            counts["reopened"]+=1
        for node in candidate["parents"]:
            ensure(not links.reviews(book,projection,withdrawn=[node]),"orphaned_review")
            counts["node_withdrawal"]+=1
        ensure(before==digest(projection) and links.reviews(book,projection)==[candidate],"changed_history")
        records.append(dict(edition=ed,input=key,reply=out["reply"],proof=proof,output=unit,
                            validation=validate,submitted=False,links=projection["records"]))
        scope()
    ensure(MentionIndex(vocabulary(works)).fingerprint==guide["lexicon"],"lexicon_drift")
    plan=dict(guide=desk.MANIFEST,scope=guide["scope"],rules=original["rules"],model=original["model"],
              source=NAMED,code=sha256(Path(links.__file__).read_bytes()).hexdigest(),
              samples=samples,automatic_promotion=False)
    seal=digest(plan)
    with Archive(BASE/"artifacts") as store:
        store.put(seal,plan)
        ids=[]
        for record in records:
            check()
            record["plan"]=seal
            ids.append(digest(record))
            store.put(ids[-1],record)
        report=dict(plan=seal,samples=ids,counts=dict(counts),human_labels=None,pending=0,
                    retrieval_eligible=False,publication_eligible=False)
        scope()
        store.put(digest(report),report)
    return seal,digest(report),dict(counts)


if __name__=="__main__":
    os.umask(0o077)
    desk.verify_directory(BASE)
    with TrialGuard(BASE,"speech-link-replay") as monitor:
        print(replay(lambda:protection(monitor.check)))
