"""Reconcile two local reading variants. Build a private review queue, not a publisher."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path

from d2_voice_control import protection
from d2_voice_audit import match
from d2_work import BASE,TrialGuard,desk,shelf

CONTROL="e6c25277ab1ece9204f041fda5ff79766a047dc2de85967b84927587cf60dbb8"
TRIAL="0971a7cfc9b68ca667d4e096aac07b3dff82697e41f986104180551f9564e8db"


def costs(ctx,expected,identity):
    def read(path):
        if not ctx.private(path) or path.stat().st_mode&0o077:
            raise ValueError("unsafe trial log")
        with path.open() as stream:
            for line in stream:
                yield json.loads(line)
    events=[e for e in read(BASE/"artifacts/jobs.jsonl") if e["key"] in expected]
    usage=match(events,read(BASE/"model.jsonl"),expected,identity)
    pauses=[]
    cooled=None
    for event in events:
        when=datetime.fromisoformat(event["at"]).timestamp()
        if event["status"]=="cooldown":
            cooled=when
        elif event["status"]=="started" and cooled is not None:
            pauses.append(int(when-cooled))
            cooled=None
    usage["batch_gaps"]=pauses
    return usage


def run(check,receipt):
    items,access,scope=shelf(check)
    import context_desk as ctx
    import voice_review as vr
    from catalog.services.academic_links import MentionIndex,vocabulary
    from catalog.services.academic_reading import authorized_volume,digest,ensure
    from django.contrib.auth import get_user_model
    from theory_jobs import Archive
    actor=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    guide=ctx.artifact(ctx.MANIFEST)
    people=ctx.artifact(ctx.PERSON_INDEX)
    index=MentionIndex(vocabulary({item["work"] for item in items}))
    names=[e["term"] for e in index.entries.values() if e["kind"]=="person"]
    trial=ctx.artifact(TRIAL)
    report=ctx.artifact(receipt)
    ensure(trial["index"]==ctx.PERSON_INDEX and report["plan"]==TRIAL
           and trial["publication_eligible"] is False and report["retrieval_eligible"] is False
           and guide["lexicon"]==people["lexicon"]==index.fingerprint,"changed_trial")
    hashes=lambda x:sha256(Path(x.__file__).read_bytes()).hexdigest()
    ensure(trial["model"]["code"][:2]==[hashes(vr.sr),hashes(vr.choice)] and
           trial["code"][1]==hashes(vr.speech_links),"protocol_changed")
    by_position=defaultdict(dict)
    keys={}
    for record_id in report["results"]:
        entry=ctx.artifact(record_id)
        ensure(not entry["submitted"] and entry["arm"] in trial["arms"] and
               entry["input"] not in keys,"duplicate_or_promoted")
        keys[entry["input"]]=("choice-books",entry["arm"],entry["reply"])
        by_position[entry["position"]][entry["arm"]]=record_id
    plan=dict(trial=TRIAL,result=receipt,guide=ctx.MANIFEST,scope=guide["scope"],index=ctx.PERSON_INDEX,
              model=trial["model"],links=hashes(vr.speech_links),rules=hashes(vr.sr),automatic_promotion=False)
    samples=[]
    stats=Counter()
    matrix=Counter()
    for left,right in trial["pairs"]:
        scope()
        ed=left["edition"]
        ensure(right["edition"]==ed and left["term"]==right["term"] and left["page"]!=right["page"]
               and left["category"]=="report" and right["category"]=="mention","inconsistent_pair")
        actor.refresh_from_db()
        ctx.access(actor)
        ctx.authorized(actor,guide,[ed])
        item=next(r for r in items if r["edition"]==ed)
        book=authorized_volume(item,access,check,raw_only=True)
        pointer=guide["books"][ed]
        raw=ctx.artifact(pointer["key"],pointer["body"])
        positions={p["id"]:p for p in ctx.artifact(people["books"][ed])["positions"]}
        for source in (left,right):
            check()
            pos=positions[source["id"]]
            ensure(all(source[key]==pos[key] for key in ("term","name","proof","category","page","start","end")),
                   "different_reference")
            page=book.pages[pos["page"]-1]
            a,b=pos["start"],pos["end"]
            row,=[r for n,uid,s,r in ctx.ctx.browse(raw["pages"],"term",{pos["term"]},check)
                  if n==page.number and uid==page.key and s==page.checksum and r[:2]==[a,b]]
            ctx.ctx.verify_row(page.text,row,index.entries)
            proof=book.evidence([(page.number,a,b)])
            ensure(proof["id"]==pos["proof"] and digest(book.verify(proof)[0])==source["text"],"bad_text")
            sample=dict(edition=ed,uid=page.key,checksum=page.checksum,row=row,page=page.number,
                        position=pos["id"],arms=by_position.pop(pos["id"]))
            ensure(set(sample["arms"])==set(vr.choice.ARMS),"incomplete_arms")
            packet,shape=vr.sr.prepare(book,proof,names)
            answers=[]
            for arm in vr.choice.ARMS:
                answer,fragments,issues=vr.check_arm(plan,sample,arm,book,proof,packet,shape,names)
                answers.append(answer)
                stats["bound_replies"]+=1
                stats["name_in_statement_"+arm]+=page.text[pos["left"]:pos["right"]] in answer["statement"]
                stats["needs_context_"+arm]+=answer["kind"]=="待辨"
            for key in (*vr.LABELS,"speaker","limit"):
                stats["different_"+key]+=answers[0][key]!=answers[1][key]
            matrix[pos["category"]+"_"+"".join("0" if a["speaker"]=="0" else "1" for a in answers)]+=1
            samples.append(sample)
        scope()
    ensure(not by_position and len(samples)==24 and len(keys)==48,"missing_result")
    plan["samples"]=sorted(samples,key=lambda v:digest(["independent-reader",v["position"]]))
    control=ctx.artifact(CONTROL)
    control_keys={r["key"]:("choice-control",r["arm"],r["reply"]) for r in control["receipts"]}
    for key,(_,_,stamp) in control_keys.items():
        ctx.artifact(key,stamp)
    use={k:costs(ctx,v,plan["model"]["model"]) for k,v in [("control",control_keys),("books",keys)]}
    summary=dict(plan=digest(plan),fields=dict(stats),patterns=dict(matrix),usage=use,
                 expert_grade=None,allocation_saved=None)
    scope()
    with Archive(BASE/"artifacts") as store:
        store.put(digest(plan),plan)
        store.put(digest(summary),summary)
    return dict(receipt=digest(summary),**summary)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--receipt",required=True)
    args=parser.parse_args()
    os.umask(0o077)
    desk.verify_directory(BASE)
    with TrialGuard(BASE,"choice-panel") as monitor:
        print(run(lambda:protection(monitor.check),args.receipt))
