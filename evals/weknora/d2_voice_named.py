"""Audit typed speaker positions and compare an unchanged reader against independent surface cues."""
import argparse
from collections import Counter
from hashlib import sha256
import os
from pathlib import Path

from d2_voice_cycle import Batches, Treatment, cooldown, resident
from d2_voice_control import protection
from d2_work import BASE, TrialGuard, desk, shelf


def select(rows):
    """Prefer distinct books, balance one-name and several-name cases where available."""
    key=lambda r:r["rank"]
    groups=[sorted((r for r in rows if (r["options"]>1)==multiple),key=key)
            for multiple in (True,False)]
    picked=[]
    for distinct in (True,False):
        while len(picked)<8:
            n=len(picked)
            for group in groups:
                if len(picked)==8:
                    break
                for row in group:
                    if any(p["proof"]==row["proof"] or (distinct and p["work"]==row["work"]) for p in picked):
                        continue
                    picked.append(row)
                    break
            if len(picked)==n:
                break
    return picked


def run(check,store,reader):
    items,statuses,scope=shelf(check)
    import context_desk as ctx
    from django.contrib.auth import get_user_model
    from catalog.services.academic_links import MentionIndex,vocabulary
    from catalog.services.academic_reading import authorized_volume,digest,ensure
    from catalog.services.retrieval import speech_evidence as se,source_reading as sr
    from voice_review import REPORT
    actor=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    guide=ctx.artifact(ctx.MANIFEST)
    index=MentionIndex(vocabulary({r["work"] for r in items}))
    people=[e["term"] for e in index.entries.values() if e["kind"]=="person"]
    report=ctx.artifact(REPORT)
    prior=ctx.artifact(report["plan"])
    excluded={ctx.artifact(key)["proof"]["id"] for key in report["samples"]}
    speech=ctx.artifact(ctx.SPEECH)
    code=lambda path:sha256(Path(path).read_bytes()).hexdigest()
    ensure(index.fingerprint==guide["lexicon"] and prior["model"]==reader.identity and
           prior["rules"]==code(sr.__file__) and speech["code"][0]==code(se.__file__) and
           prior["scope"]==speech["scope"]==guide["scope"],"changed_protocol")

    def current(ed):
        scope()
        actor.refresh_from_db()
        ctx.access(actor)
        ctx.authorized(actor,guide,[ed])

    candidates=[]
    counts=Counter()
    for item,k in zip(items,speech["books"],strict=True):
        check()
        ed=item["edition"]
        part=ctx.artifact(k)
        ensure(part["edition"]==ed and part["revision"]==item["revision"] and
               part["approved"] is False,"changed_edition")
        nodes=[n for n in part["nodes"] if n["kind"]=="speech_location" and n["mentions"]]
        if not nodes:
            continue
        current(ed)
        counts["editions"]+=1
        book=authorized_volume(item,statuses,check,raw_only=True)
        for node in nodes:
            check()
            a,b=node["range"]
            proof=book.evidence([(node["page"],a,b)])
            request,shape=sr.prepare(book,proof,people)
            options=request["people"]
            frames=se.inspect(book,proof,people)
            hit,=[r for r in frames if r["id"]==node["id"]]
            speaker,=book.verify(hit["evidence"]["speaker"])
            ensure(node["refs"][0]==proof["id"] and
                   node["spans"]["speaker"][2]==hit["evidence"]["speaker"]["id"],"wrong_hint")
            offered=speaker in options.values()
            ambiguous=bool(node["flags"] or len(frames)!=1)
            counts.update(positions=1,offered=int(offered),multiple_options=int(len(options)>1),
                          ambiguous=int(ambiguous),overlap=int(proof["id"] in excluded))
            if not offered or ambiguous or proof["id"] in excluded or not 24<=b-a<=140:
                continue
            key=digest([sr.VERSION,reader.identity,proof["id"],sr.INSTRUCTION,request,shape])
            candidates.append(dict(edition=ed,work=item["work"],page=node["page"],start=a,end=b,
                proof=proof["id"],speaker=hit["evidence"]["speaker"]["id"],options=len(options),
                rank=digest(["named-probe-1",proof["id"]]),input=key))
        current(ed)
    ensure(counts["positions"]==speech["counts"]["mention_linked"],"lost_positions")
    selected=select(candidates)
    scheme=dict(previous=REPORT,speech=ctx.SPEECH,model=reader.identity,script=code(__file__),
                counts=dict(counts),eligible=len(candidates),locations=selected,expert_grade=None,
                retrieval_eligible=False,publication_eligible=False)
    plan=digest(scheme)
    store.put(plan,scheme)
    print("sealed",plan,dict(counts),"eligible",len(candidates),"selected",len(selected),flush=True)
    results=[]
    for row in selected:
        ed=row["edition"]
        current(ed)
        item=next(r for r in items if r["edition"]==ed)
        book=authorized_volume(item,statuses,check,raw_only=True)
        proof=book.evidence([(row["page"],row["start"],row["end"])])
        packet,shape=sr.prepare(book,proof,people)
        key=digest([sr.VERSION,reader.identity,proof["id"],sr.INSTRUCTION,packet,shape])
        ensure(proof["id"]==row["proof"] and key==row["input"],"scope_changed")
        # The reader receives the unchanged sentence and choices, never the target or hint.
        raw=reader.next("named-reading",key,packet,shape,lambda:current(ed))
        if raw is None:
            break
        sr.validate(raw,shape)
        frame,=se.inspect(book,proof,people)
        ensure(frame["evidence"]["speaker"]["id"]==row["speaker"],"stale_speaker")
        target,=book.verify(frame["evidence"]["speaker"])
        chosen=packet["people"].get(raw["speaker"])
        results.append(dict(key=key,reply=digest(raw),selected=bool(chosen),matches=chosen==target,
                            mode=raw["mode"]==frame["mode_hint"],held=raw["kind"]=="待辨"))
        current(ed)
    scope()
    ensure(MentionIndex(vocabulary({r["work"] for r in items})).fingerprint==index.fingerprint,
           "lexicon_changed")
    pending=len(selected)-len(results)
    totals={} if pending else {k:sum(row[k] for row in results) for k in ("selected","matches","mode","held")}
    record=dict(plan=plan,pending=pending,results=results,agreement_with_pattern=totals,expert_grade=None)
    store.put(digest(record),record)
    return digest(record),pending,totals


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--batches",type=int,choices=range(3),default=0)
    args=parser.parse_args()
    os.umask(0o077)
    desk.verify_directory(BASE)
    try:
        with TrialGuard(BASE,"named-speakers") as guard:
            def check():
                protection(guard.check)
            check()
            from readonly import g
            from theory_jobs import Archive
            with Archive(BASE/"artifacts") as store:
                if args.batches:
                    cooldown(check,lambda:not resident(check))
                client=Batches(check,store,args.batches)
                try:
                    print(run(check,store,Treatment(client,"options")))
                finally:
                    client.close()
                    print(dict(client.usage))
    except InterruptedError:
        raise SystemExit(42)
