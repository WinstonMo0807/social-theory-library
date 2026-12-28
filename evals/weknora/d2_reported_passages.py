"""Reconcile complete quotes, candidate speech reports and their independent evidence."""
from collections import Counter
from pathlib import Path
from time import sleep

from d2_continuous import BASE, FOLDER, CATALOG, guarded, safe, key, freeze, locked, valid, sha, sources
from d2_continuous_clauses import AUDIT
from d2_continuous_notes import SEAL

ROOT = BASE/"reporting-1"


def run(check, store):
    from d2_work import desk
    from catalog.services.retrieval import reported_passages as rp
    from catalog.services.academic_links import vocabulary, MentionIndex
    from reading.academic_reference import research_reference
    from reading import research
    from django.contrib.auth import get_user_model
    from context_desk import MANIFEST

    ROOT.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(ROOT)
    actor=get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    previous = locked(FOLDER/"audit.json",AUDIT)
    pilot = locked(FOLDER/"plan.json",SEAL)
    guide = store.get(MANIFEST)
    valid(key(guide)==MANIFEST and previous["prior"]==pilot["scope"]==CATALOG,"stale")
    works={r["work"] for r in guide["books"].values()}
    index=MentionIndex(vocabulary(works))
    valid(index.fingerprint==guide["lexicon"],"changed_lexicon")
    names=rp.Names(index.entries)
    fingerprint=key([rp.VERSION,sha(Path(rp.__file__)),rp.cues.PROTOCOL,sha(Path(rp.marks.__file__)),
                     CATALOG,AUDIT,index.fingerprint])
    entries, detail, stats, links, cases = {},{},Counter(),Counter(),Counter()
    for n,book,plan,atlas,_,current,cr in sources(check,store,all_books=True):
        current()
        ed = book.source["edition"]
        actor.refresh_from_db()
        valid(actor.is_active and not actor.is_staff,"role")
        handle=key([fingerprint,book.snapshot,key(atlas)])
        data=store.step("reported-passages",handle,
                        lambda:rp.compile_book(book,plan,atlas,names,check),current)
        valid(data["snapshot"]==book.snapshot and data["atlas"]==key(atlas)
              and data["marks"]==previous["targets"][ed]["traces"]
              and data["version"]==rp.VERSION,"report")
        records=data["reports"]
        graph=rp.graph(book,records)
        valid(len(graph.nodes)==2*len(records) and not graph.collection(kind="reading_lead"),"missing")
        stats.update(data["counts"])
        links.update(editions=1,editions_with_reports=int(bool(records)),nodes=len(graph.nodes),
                     evidence=len({p["id"] for r in records for _,p in rp.evidence(r)}))
        # Every cross-page quotation is re-opened, plus the first candidate per edition.
        for i,record in enumerate(records):
            if i%20==0:
                check()
            valid(not record["speaker_verified"] and record["stance"]=="未明","stance")
            joined=len(record["passage"]["segments"])>1
            if joined or i==0:
                current()
                proof=record["passage"]
                reference=research_reference(actor,book,proof)
                fresh=research.resolve_reference(reference["reference"],research.citation_reader(actor),strict=True)
                valid(fresh["quote"]=="\n".join(book.verify(proof)),"changed_quote")
                links.update(opened=1,cross=int(joined))
            if i==0:
                for source in dict.fromkeys([record["id"],*[p["id"] for _,p in rp.evidence(record)]]):
                    check()
                    after=rp.graph(book,records,withdrawn=[source])
                    valid(set(after.nodes)==set(graph.nodes)-graph.affected([source]),"dangling")
                    links["withdrawals"]+=1
                valid(rp.graph(book,records).nodes==graph.nodes,"recovery")
        if str(n) in pilot["books"]:
            saved=pilot["books"][str(n)]
            run=saved["run"]
            rows=list(cr.lines(book,plan,run,check))
            audit=rp.marks.audit(book,plan,run,check)
            valid(audit["id"]==previous["candidates"][ed]["quote_id"]
                  and key([vars(r) for r in rows])==saved["route"],"wrong_passage")
            states=rp.line_scopes(rows,audit)
            counts=rp.risk_counts(rows,states)
            cases.update(counts)
            detail[ed]=dict(states=key(states),counts=dict(counts))
            print("interval",n,dict(counts),flush=True)
        entries[ed]=dict(receipt=[handle,key(data)],snapshot=book.snapshot)
        current()
        if not n%4:
            print("through",n,stats["pair_report"],links["cross"],flush=True)
            sleep(.45)
    current()
    valid(stats["markers"]==previous["punctuation"]["markers"] and
          stats["pairs"]==previous["punctuation"]["pairs"] and
          cases["lines"]==538 and cases["old"]==155 and
          cases["old"]==sum(cases[n] for n in ("old_bounded","old_ambiguous","old_unsubstantiated"))
          and len(entries)==58 and links["cross"]==stats["joined"],"coverage")
    valid(MentionIndex(vocabulary(works)).fingerprint==index.fingerprint,"changed_lexicon")
    report=dict(version=rp.VERSION, prior=AUDIT, plan=SEAL, atlas=CATALOG, lexicon=index.fingerprint,
                protocol=fingerprint,code=sha(Path(rp.__file__)),scope=MANIFEST,entries=entries,
                pilot=detail,lines=dict(cases),counts=dict(stats),links=dict(links),state="unreviewed")
    print("reports",freeze(ROOT/"passages.json",report),dict(stats),dict(links),dict(cases),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("reported-passages",run))
