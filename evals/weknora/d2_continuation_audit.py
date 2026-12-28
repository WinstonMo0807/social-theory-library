"""All pairs on the sealed route. No write access to books, citations or decisions."""
from argparse import ArgumentParser
from collections import Counter
from time import sleep

from d2_continuation import (SHELF,ROOT,FOLDER,files,safe,desk,locked,shelf,volume,source,stored,
                              lexicon,freeze,valid,key,guarded)
from d2_voice_scope_audit import PLAN,ANSWERS,inquiry
from d2_reported_passages import ROOT as REPORT_ROOT

REPORTS="c8a992645aaf8cb8d2816fdd07f0d52d3ebe7f24e6bcf57ad966824c90264f1c"


def reopen(book,proof,reader,check):
    """Validate each bounded reader request and reconcile the entire original proof."""
    from reading.academic_reference import research_reference
    from reading import research
    expected=book.verify(proof)
    segments=proof["segments"]
    recovered=[]
    full=[]
    for at in range(0,len(segments),20):
        check()
        part=book.evidence([(s["page_number"],s["start"],s["end"]) for s in segments[at:at+20]])
        citation=research_reference(reader,book,part)
        response=research.resolve_reference(citation["reference"],research.citation_reader(reader),strict=True)
        valid(response["source_status"]=="available" and
              response["quote"]=="\n".join(book.verify(part)),"reader_mismatch")
        recovered.append(response["quote"])
        full.extend(part["segments"])
    valid(full==segments and "\n".join(recovered)=="\n".join(expected),"incomplete_readback")
    return len(recovered)


def previous_questions(q,receipt,forms,store,check):
    from d2_ordered_read import fetch
    previous=locked(inquiry.ROOT/"plan.json",PLAN)
    answers=locked(inquiry.ROOT/"answers.json",ANSWERS)
    valid(answers["plan"]==PLAN and inquiry.protocol()==previous["protocol"],"previous")
    results,counts=[],Counter()
    for i,w,probes,current in inquiry.sources(check,store):
        ed=w.book.source["edition"]
        valid(previous["books"][str(i)]==inquiry.identity(w,probes),"wrong_question")
        table=stored(store,receipt["books"][ed])
        atlas=fetch(store,table["atlas"])
        for probe,(handle,stamp,bound) in zip(probes,answers["books"][str(i)],strict=True):
            check()
            raw=store.get(handle)
            valid(key(raw)==stamp and w.request(probe,inquiry.MODEL)[0]==handle,"wrong_answer")
            row=w.bind(probe,inquiry.MODEL,raw)
            valid(key(row)==bound,"changed_question")
            matches=[]
            for proof in row["proofs"]:
                clip=proof["ref"]
                found=list(q.selected(w.book,atlas,table,forms,check,clip=clip))
                matches.extend((clip["id"],n["id"]) for n,f in found)
                counts.update(clips=1,inside=int(bool(found)))
            counts.update(questions=1,contexts=int(bool(matches)))
            results.append([handle,matches])
        current()
    valid(counts["questions"]==33 and counts["clips"]==138,"missing_cases")
    return dict(counts=dict(counts),results=key(results))


def audit(check,store,stamp):
    from catalog.services.retrieval import quote_continuation as q
    from django.contrib.auth import get_user_model
    desk.verify_directory(ROOT)
    receipt=locked(ROOT/"shelf.json",stamp)
    forms=q.speech.Forms(lexicon(store))
    valid(files(q)==receipt["code"] and receipt["shelf"]==SHELF and
          receipt["lexicon"]==forms.lexicon and receipt["state"]=="private_locations","changed")
    manifest=locked(FOLDER/"shelf.json",SHELF)
    desk.verify_directory(REPORT_ROOT)
    prior=locked(REPORT_ROOT/"passages.json",REPORTS)
    valid(prior["lexicon"]==forms.lexicon and prior["version"]==q.reports.VERSION,"stale_reports")
    items,access,current=shelf(check)
    reader=get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    stats,books=Counter(),{}
    for i,item in enumerate(items,1):
        current()
        ed=item["edition"]
        book,plan=volume(item,access,store,check,current)
        atlas,_=source(book,store,manifest)
        table=stored(store,receipt["books"][ed])
        handle,seal=prior["entries"][ed]["receipt"]
        old=store.get(handle)
        valid(key(old)==seal and old["snapshot"]==book.snapshot and old["atlas"]==table["atlas"],"old_source")
        existing={r["passage"]["id"]:r["passage"] for r in old["reports"]}
        stats.update(previous=len(existing))
        args=(book,atlas,table,forms,check)
        rows={}
        chosen={}
        # Disjoint coordinates, even when two speakers happen to use the same words.
        for row,(node,fields) in zip(table["rows"],q.selected(*args),strict=True):
            passage=fields["passage"]
            if passage["id"] in existing:
                valid(passage==existing[passage["id"]],"changed_span")
                stats.update(in_both=1)
            else:
                stats.update(added=1,added_actor=int(node["actor_searchable"]))
            uid=node["id"]
            valid(uid==row["uid"] and uid not in rows,"repeated")
            a,b=q.edge(passage),q.edge(passage,True)
            valid(("before" not in fields or q.edge(fields["before"],True)<=a) and
                  ("after" not in fields or b<=q.edge(fields["after"])),"overlap")
            for ref in fields.values():
                book.verify(ref)
            if node["actor_searchable"]:
                valid(not q.BLOCK.intersection(node["flags"]) and "verb" in fields,"unsafe")
            stats.update(positions=1,fields=len(fields),actor=int(node["actor_searchable"]),
                         context=int("after" in fields),joined=int(len(passage["segments"])>1))
            labels=["any"]
            if len(passage["segments"])>20:
                valid(not node["actor_searchable"],"oversized_attribution")
                labels.append("long_"+uid)
                stats.update(oversized=1)
            if len(passage["segments"])>1:
                labels.append("pages")
            if row["boundary"]:
                labels.append("windows")
            if node["actor_searchable"]:
                labels.append("actor")
            if "condition" in fields:
                labels.append("condition")
            for label in labels:
                if label not in chosen or uid<chosen[label]:
                    chosen[label]=uid
            rows[uid]=(node,fields,row)
        sample=[rows[u] for u in sorted(set(chosen.values()))]
        items_here=[(n,f) for n,f,r in sample]
        visible=q.graph(book,items_here)
        valid(len(visible.nodes)==2*len(sample),"incomplete")
        opened=set()
        reader.refresh_from_db()
        valid(reader.is_active and not reader.is_staff,"reader")
        for node,fields,row in sample:
            check()
            uid=node["id"]
            # Use a real run of letters after the first sentence. This is a
            # deterministic positioning probe, not a question or a blind score.
            ref=fields["passage"]
            start=tuple(row["second"])
            stop=tuple(row["stop"])
            later=q.value(book,q.span(book,start,stop))[:-1]
            offset=next(j for j,c in enumerate(later) if c.isalpha())
            prefix=len(q.value(book,ref))-1-len(later)
            clip=q.speech.notes.narrow(book,ref,prefix+offset,prefix+min(offset+12,len(later)))
            word=q.value(book,clip)
            actor=q.value(book,fields["actor"]) if node["actor_searchable"] else ""
            found={x["id"] for x,y in q.selected(*args,clip=clip,query=word,actor=actor)}
            valid(uid in found,"lost_continuation")
            stats.update(probes=1,with_actor=int(bool(actor)))
            for name in ("after","before"):
                if name in fields:
                    valid(all(x["id"]!=uid for x,y in q.selected(*args,clip=fields[name])),"outside")
                    stats.update(outside=1)
            for proof in [clip,*fields.values()]:
                if proof["id"] in opened:
                    continue
                check()
                groups=reopen(book,proof,reader,check)
                stats.update(groups=groups,split=int(groups>1))
                opened.add(proof["id"])
                stats.update(reopened=1,cross_open=int(len(proof["segments"])>1))
            for remove in [uid,*node["refs"]]:
                check()
                left=q.graph(book,items_here,[remove])
                expected=set(visible.nodes)-visible.affected([remove])
                valid(uid not in left.nodes and expected==set(left.nodes) and
                      all(left.nodes[k]==visible.nodes[k] for k in expected),"wrong_removal")
                stats.update(withdrawals=1,local=int(bool(expected)))
        valid(q.graph(book,items_here).nodes==visible.nodes and
              not q.graph(book,items_here,[item["rev"]]).nodes,"restore")
        books[ed]=key([chosen,sorted(opened),sorted(visible.nodes)])
        stats.update(books=1,nodes=len(visible.nodes))
        current()
        if not i%4:
            print("through",i,stats["positions"],stats["reopened"],flush=True)
            sleep(.15)
    current()
    valid(len(books)==58 and stats["positions"]==receipt["counts"]["saved"] and
          stats["actor"]==receipt["counts"]["actor"],"coverage")
    pilot=previous_questions(q,receipt,forms,store,check)
    current()
    valid(forms.lexicon==lexicon(store).fingerprint,"lexicon_changed")
    report=dict(source=stamp,versions=books,counts=dict(stats),pilot=pilot,plan=PLAN,answers=ANSWERS,prior=REPORTS,
                state="private_locations")
    print("audit",freeze(ROOT/"audit.json",report),dict(stats),pilot,flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("shelf")
    args=parser.parse_args()
    safe(lambda:guarded("continuation-check",lambda check,store:audit(check,store,args.shelf)))
