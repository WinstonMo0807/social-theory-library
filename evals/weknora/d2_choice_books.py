"""Match an explicit reporting construction with another use of that spelling in the same edition.

The second use is an unlabeled comparator. Lack of a narrow verb match is not a negative label.
"""
from collections import defaultdict,Counter
from hashlib import sha256
from pathlib import Path

from d2_choice_run import main,fingerprint
from d2_voice_books import verify_note
from d2_work import shelf


def pair_positions(rows):
    """Never compare different spellings or select the same sentence twice."""
    from catalog.services.academic_reading import digest
    groups=defaultdict(lambda:defaultdict(list))
    for row in rows:
        groups[row["edition"],row["term"]][row["category"]].append(row)
    rank=lambda p:digest(["within-edition-1",p["id"]])
    proposals=[]
    for group in groups.values():
        if not group["report"] or not group["mention"]:
            continue
        other=sorted(group["mention"],key=rank)
        for i,pos in enumerate(sorted(group["report"],key=rank)):
            alternative=next((p for p in other[i%len(other):]+other[:i%len(other)] if
                              p["page"]!=pos["page"] and p["text"]!=pos["text"]),None)
            if alternative:
                proposals.append((pos,alternative))
    chosen=[]
    texts,works=set(),set()
    for distinct in (True,False):
        for left,right in sorted(proposals,key=lambda pair:rank(pair[0])):
            if (distinct and left["work"] in works) or texts.intersection([left["text"],right["text"]]):
                continue
            texts.update([left["text"],right["text"]])
            works.add(left["work"])
            chosen.append([left,right])
            if len(chosen)==12:
                return chosen
    return chosen


def new_sample(book,pos,people,previous,seen):
    from catalog.services.academic_reading import digest,ensure
    from catalog.services.retrieval import source_reading as sr,speech_evidence as se
    a,b=pos["start"],pos["end"]
    if not 24<=b-a<=140 or b!=pos["cut"] or pos["category"]=="ambiguous" or pos["proof"] in previous:
        return None
    proof=book.evidence([(pos["page"],a,b)])
    text,=book.verify(proof)
    ensure(proof["id"]==pos["proof"],"wrong_passage")
    if digest(text) in seen:
        return None
    target=book.pages[pos["page"]-1].text[pos["left"]:pos["right"]]
    packet,_=sr.prepare(book,proof,people)
    if list(packet["people"].values())!=[target] or text.count(target)!=1:
        return None
    frames=se.inspect(book,proof,people)
    if pos["category"]=="report":
        if len(frames)!=1 or frames[0]["id"]!=pos["frames"][0]["id"]:
            return None
    elif frames:
        return None
    return {k:pos[k] for k in ("id","edition","term","page","start","end","proof","name","category")} | {
        "work":book.source["work"],"text":digest(text)}


def run(check,store,reader):
    items,access,scope=shelf(check)
    import context_desk as ctx
    import voice_review as vr
    from django.contrib.auth import get_user_model
    from catalog.services.academic_reading import digest,ensure,authorized_volume
    from catalog.services.academic_links import MentionIndex,vocabulary
    from catalog.services.retrieval import speech_links,speaker_choice as sc,speaker_index as si
    actor=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    works={item["work"] for item in items}
    index=MentionIndex(vocabulary(works))
    people=[e["term"] for e in index.entries.values() if e["kind"]=="person"]
    report=ctx.artifact(ctx.PERSON_INDEX)
    guide=ctx.artifact(ctx.MANIFEST)
    ensure(report["guide"]==ctx.MANIFEST and report["lexicon"]==index.fingerprint==guide["lexicon"]
           and report["code"]==sha256(Path(si.__file__).read_bytes()).hexdigest()
           and not report["approved"],"changed_guide")
    old=[ctx.artifact(r)["proof"] for k in (vr.REPORT,vr.NAMED[1]) for r in ctx.artifact(k)["samples"]]
    previous={p["id"] for p in old}
    seen={p["segments"][0]["content_hash"] for p in old}
    ensure(len(previous)==66,"changed_prior")
    def current(ed):
        scope()
        actor.refresh_from_db()
        ctx.access(actor)
        ctx.authorized(actor,guide,[ed])
        ensure(MentionIndex(vocabulary(works)).fingerprint==index.fingerprint,"changed_terms")
    pool=[]
    for item in items:
        check()
        ed=item["edition"]
        compiled=ctx.artifact(report["books"][ed])
        if not any(p["category"]=="report" for p in compiled["positions"]):
            continue
        current(ed)
        book=authorized_volume(item,access,check,raw_only=True)
        for i,pos in enumerate(si.collect([compiled],{ed:item},index.fingerprint)):
            if i%32==0:
                check()
            sample=new_sample(book,pos,people,previous,seen)
            if sample:
                pool.append(sample)
        del book
    pairs=pair_positions(pool)
    ensure(pairs,"no_pairs")
    plan=dict(index=ctx.PERSON_INDEX,previous=[vr.REPORT,vr.NAMED[1]],pairs=pairs,arms=list(sc.ARMS),
              model=reader.profile(),code=fingerprint(__file__,speech_links.__file__),
              order="alternating-within-pair",expert_grade=None,publication_eligible=False,
              retrieval_eligible=False)
    scope()
    seal=digest(plan)
    store.put(seal,plan)
    print("sealed",seal,"pairs",len(pairs),"works",len({p[0]["work"] for p in pairs}),flush=True)
    results=[]
    tally=defaultdict(Counter)
    expected=len(pairs)*4
    for i,pair in enumerate(pairs):
        ed=pair[0]["edition"]
        current(ed)
        book=authorized_volume(next(r for r in items if r["edition"]==ed),access,check,raw_only=True)
        for j,pos in enumerate(pair if i%2==0 else reversed(pair)):
            proof=book.evidence([(pos["page"],pos["start"],pos["end"])])
            ensure(pos["proof"]==proof["id"] and pos["text"]==digest(book.verify(proof)[0]),"source_drift")
            packet,shape=sc.sr.prepare(book,proof,people)
            for arm in (sc.ARMS if (i+j)%2==0 else reversed(sc.ARMS)):
                reply=reader.read("choice-books",arm,packet,shape,pos["proof"],lambda:current(ed))
                if reply is None:
                    return dict(plan=seal,pending=expected-len(results))
                key,raw,canonical=reply
                profile=dict(reader.profile(),arm=arm,wire=key)
                bound=digest([sc.sr.VERSION,profile,proof["id"],sc.sr.INSTRUCTION,packet,shape])
                linked=speech_links.bind(book,proof,packet,canonical,profile,bound,people)
                trace=verify_note(book,linked["output"],proof,actor)
                reviews=speech_links.reviews(book,linked)
                ensure(len(reviews)==int(pos["category"]=="report"),"changed_comparator")
                current(ed)
                record=dict(plan=seal,arm=arm,position=pos["id"],input=key,reply=digest(raw),bound=bound,
                            canonical=canonical,projection=linked,validation=trace,submitted=False)
                store.put(digest(record),record)
                results.append(digest(record))
                selected=canonical["speaker"]!="0"
                tally[arm+"_"+pos["category"]].update(count=1,selected=selected,
                    agreement=sum(r["comparison"]=="same_text" for r in reviews),
                    unavailable=canonical["kind"]=="待辨",reopened=len(trace["positions"]),
                    withdrawals=trace["removed"])
        print("checked pairs",i+1,flush=True)
    ensure(len(set(results))==expected,"lost_trial")
    scope()
    result=dict(plan=seal,results=results,counts={k:dict(v) for k,v in tally.items()},
                human_labels=None,publication_eligible=False,retrieval_eligible=False)
    store.put(digest(result),result)
    return dict(receipt=digest(result),counts=result["counts"])


if __name__=="__main__":
    main("choice-books",run,12)
