"""Check the actual signed Mac bundle against readable pages. Never submit a human rating."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from pressure_guard import TrialGuard

BASE=Path.home()/".local/share/stl/weknora-standard/d2-20261225"


def attribution_counts(packet,raw,people):
    """Separate missing options from unselected options. A visible name need not be the speaker."""
    from catalog.services.intelligence_claim_voice import source_names,SIGNAL
    from catalog.services.retrieval.speech_evidence import frames
    text="".join(part for _,part in packet["focus"])
    adjacent=source_names(people,{0:dict(exact=packet["before"]),1:dict(exact=packet["after"])})
    possible=source_names(people,{0:dict(exact=text)})
    visible=packet["people"]
    direct=[f for f in frames(text,visible.values()) if f["speaker"] in visible.values()]
    return Counter(sentences=1,any_option=int(bool(visible)),options=len(visible),
                   filtered=int(bool(possible) and not visible),name_selected=int(raw["speaker"]!="0"),
                   nearby_only=int(bool(adjacent) and not visible),cue=int(bool(SIGNAL.search(text))),
                   explicit_pattern=int(bool(direct)),
                   unselected_pattern=int(bool(direct) and raw["speaker"]=="0"))


def audit(check):
    from readonly import g
    import context_desk as desk
    import research_desk as app
    import voice_review as vr
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import ensure, digest
    from catalog.services.retrieval import speech_evidence
    from django.contrib.auth import get_user_model
    from django.db import connection
    bundle=Path(os.environ["ST"]).resolve()
    ensure(bundle.name=="Resources" and bundle.parent.parent.suffix==".app","wrong_package")
    code={}
    for module in (desk,app,vr,vr.sr,speech_evidence,vr.speech_links):
        path=Path(module.__file__).resolve()
        ensure(path.is_relative_to(bundle),"unbundled_module")
        code[module.__name__]=sha256(path.read_bytes()).hexdigest()
    with connection.cursor() as c:
        c.execute("SHOW transaction_read_only")
        ensure(c.fetchone()[0]=="on","read_only")
    users=get_user_model().objects.filter(is_active=True)
    admin=users.get(username="stl-test-admin")
    reader=users.get(username="stl-test-reader")
    plan=desk.artifact(vr.PLAN)
    source=desk.artifact(desk.MANIFEST)
    results=desk.artifact(vr.REPORT)
    ensure(results["pending"]==0 and len(results["samples"])==len(plan["samples"])==58,
           "incomplete_report")
    index=vr.MentionIndex(vr.vocabulary({b["work"] for b in source["books"].values()}))
    ensure(index.fingerprint==source["lexicon"],"changed_lexicon")
    people=[e["term"] for e in index.entries.values() if e["kind"]=="person"]
    counts=Counter()
    attribution={"all":Counter(),"scholar":Counter(),"participant":Counter()}
    try:
        app.serve(reader,dict(voiceSample=True))
    except PermissionError:
        counts["denied"]+=1
    else:
        raise ValueError("unexpected_reader_access")
    all_ids=set()
    opened=time.monotonic()
    for i,sample in enumerate(plan["samples"]):
        check()
        value=app.serve(admin,dict(voiceSample=True,index=i))
        ensure(value["index"]==i and value["total"]==58 and value["id"] not in all_ids,"wrong_sample")
        all_ids.add(value["id"])
        if not value["saved"]:
            ensure(not value["labels"] and value["limit"] is None and value["model"] is None,"revealed_draft")
            counts["masked"]+=1
        ed=source["books"][sample["edition"]]
        page=RevisionPage.objects.get(pk=sample["uid"],document_revision_id=ed["revision"])
        a,b=sample["row"][:2]
        ensure(digest(page.text)==page.content_hash==sample["checksum"] and
               value["exact"]==page.text[a:b] and value["before"]==page.text[max(0,a-100):a] and
               value["after"]==page.text[b:b+100] and value["pageTarget"]==
               dict(asset=ed["asset"],revision=ed["revision"],page=sample["page"]),"source_mismatch")
        ensure("".join("".join(f["text"] for f in value["fragments"]).split())=="".join(value["exact"].split()),"lost_clause")
        counts["blind_pages"]+=1
        # Independently verify the private files without unmasking them in the UI or simulating a reviewer.
        edition=sample["edition"]
        _,statuses,allowed=desk.authorized(admin,source,[edition])
        book=vr.authorized_volume(allowed[edition],statuses,check,raw_only=True)
        proof=book.evidence([(sample["page"],a,b)])
        packet,schema=vr.sr.prepare(book,proof,people)
        key=digest([vr.sr.VERSION,plan["model"],proof["id"],vr.sr.INSTRUCTION,packet,schema])
        ensure(digest([vr.PLAN,sample,str(admin.pk)])==value["id"],"wrong_recipient")
        raw,fragments,issues=vr.verify_result(i,book,proof,packet,people,key)
        counts["with_specific_prompt"]+=int(bool(issues))
        named=attribution_counts(packet,raw,people)
        attribution["all"].update(named)
        group={"被引学者":"scholar","受访者":"participant"}.get(raw["voice"])
        if group:
            attribution[group].update(named)
        ensure(all(raw[k] in value["choices"][k] for k in vr.LABELS),"bad_draft")
        counts["verified_replies"]+=1
        counts["speech_hints"]+=len(fragments)
        counts["speech_disputes"]+=sum(f["disputed"] for f in fragments)
        del book
        if i%4==3:
            time.sleep(.3)
    named=desk.artifact(vr.NAMED[0])
    ensure(len(named["samples"])==8,"missing_named_samples")
    for i,sample in enumerate(named["samples"]):
        check()
        value=app.serve(admin,dict(voiceSample=True,named=True,index=i))
        ensure(value["total"]==8 and value["id"] not in all_ids and
               value["id"]==digest([vr.NAMED[0],sample,str(admin.pk)]),"wrong_named_sample")
        all_ids.add(value["id"])
        if not value["saved"]:
            ensure(not value["labels"] and value["model"] is None,"named_leak")
            counts["masked_named"]+=1
        ed=sample["edition"]
        _,statuses,allowed=desk.authorized(admin,source,[ed])
        book=vr.authorized_volume(allowed[ed],statuses,check,raw_only=True)
        proof=book.evidence([(sample["page"],*sample["row"][:2])])
        ensure(book.verify(proof)==[value["exact"]],"changed_text")
        packet,schema=vr.sr.prepare(book,proof,people)
        key=digest([vr.sr.VERSION,named["model"],proof["id"],vr.sr.INSTRUCTION,packet,schema])
        raw,fragments,issues=vr.verify_result(i,book,proof,packet,people,key,named=True)
        ensure(len(fragments)==1 and fragments[0]["speaker"] in value["people"].values(),"missing_speaker")
        counts["named_replies"]+=1
        counts["named_"+fragments[0]["comparison"]]+=1
        del book
    report=desk.artifact(desk.SPEECH)
    positions={node["id"]:(ed,node) for ed,k in zip(source["books"],report["books"],strict=True)
               for node in desk.artifact(k)["nodes"] if node["kind"]=="speech_location"}
    req=dict(context=True,role="speech")
    while True:
        check()
        page=app.serve(admin,req)
        counts["batches"]+=1
        for row in page["hits"]:
            ed,node=positions.pop(row["id"])
            ensure(ed==row["edition"] and row["pairLabel"] and row["cue"],"wrong_speech")
            address=source["books"][ed]
            text=RevisionPage.objects.only("text","content_hash").get(
                document_revision_id=address["revision"],page_number=node["page"])
            a,b=node["range"]
            ensure(text.content_hash==digest(text.text) and text.text[a:b]==row["info"] and
                   row["sourceID"]==digest([str(text.pk),text.content_hash,a,b]),"stale_interval")
            for name,(x,y,proof) in node["spans"].items():
                ensure(a<=x<y<=b and proof==digest([address["revision"],[(str(text.pk),x,y,digest(text.text[x:y]))]]),
                       "bad_speech_span")
                counts["intervals"]+=1
            counts["positions"]+=1
        if not page["cursor"]:
            break
        ensure(page["hits"],"empty_continuation")
        req.update(stamp=page["stamp"],cursor=[page["cursor"]["ordinal"],page["cursor"]["edition"]])
        if counts["batches"]%4==0:
            time.sleep(.3)
    ensure(not positions and counts["positions"]==report["counts"]["positions"],"projection_not_exhausted")
    check()
    return dict(plan=vr.PLAN,model_results=vr.REPORT,named=vr.NAMED,speech=desk.SPEECH,counts=dict(counts),
                seconds=round(time.monotonic()-opened,2),code=code,decisions_written=0,
                attribution=attribution,vocabulary_size=len(set(people)))


if __name__=="__main__":
    os.umask(0o077)
    with TrialGuard(BASE,"voice-bundle") as monitor:
        result=audit(monitor.check)
    raw=json.dumps(result,sort_keys=True).encode()
    key=sha256(raw).hexdigest()
    with (BASE/("voice-bundle-"+key+".json")).open("xb") as f:
        f.write(raw)
    print(key,result["counts"],result["seconds"])
    print("person entries",result["vocabulary_size"],result["attribution"])
