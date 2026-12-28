"""Authenticated read paths in a signed candidate. Never submit a judgment or click on behalf of a human."""
from collections import Counter,defaultdict
from hashlib import sha256
import json
from math import ceil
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
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import ensure,digest,authorized_volume
    from catalog.services.retrieval import speaker_index as si
    from compilation_status import request
    root=Path(os.environ["ST"]).resolve()
    ensure(root.name=="Resources" and root.parent.parent.suffix==".app","wrong_target")
    code={}
    for m in (desk,app,vr,vr.choice,si,vr.speech_links):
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
    guide=desk.artifact(desk.MANIFEST)
    report=desk.artifact(desk.PERSON_INDEX)
    plan=desk.artifact(vr.PAIRED)
    index=vr.MentionIndex(vr.vocabulary({e["work"] for e in guide["books"].values()}))
    ensure(report["lexicon"]==index.fingerprint,"stale_terms")
    names=[e["term"] for e in index.entries.values() if e["kind"]=="person"]
    counts=Counter()
    latencies=defaultdict(list)
    def serve(mode,**params):
        check()
        start=time.monotonic()
        result=app.serve(admin,dict(context=True,role=mode,**params))
        latencies[mode].append((time.monotonic()-start)*1000)
        return result
    for req in (dict(voiceSample=True,paired=True),dict(context=True,role="person_all")):
        try:
            app.serve(reader,req)
        except PermissionError:
            counts["reader_denied"]+=1
        else:
            raise ValueError("unexpected_access")
    for i,sample in enumerate(plan["samples"]):
        check()
        ed=sample["edition"]
        response=app.serve(admin,dict(voiceSample=True,paired=True,index=i))
        ensure(response["id"]==digest([vr.PAIRED,sample,str(admin.pk)]) and response["total"]==24,
               "bad_identity")
        if not response["saved"]:
            ensure(not response["labels"] and response["limit"] is None and
                   response["model"] is None and response["alternative"] is None,"revealed")
            counts["masked"]+=1
        _,statuses,allowed=desk.authorized(admin,guide,[ed])
        book=authorized_volume(allowed[ed],statuses,check,raw_only=True)
        proof=book.evidence([(sample["page"],*sample["row"][:2])])
        packet,shape=vr.sr.prepare(book,proof,names)
        ensure(response["exact"]==book.verify(proof)[0] and response["people"]==packet["people"]
               and response["pageTarget"]==dict(asset=allowed[ed]["asset"],revision=allowed[ed]["rev"],
                                                page=sample["page"]),"source_mismatch")
        for arm in vr.choice.ARMS:
            vr.check_arm(plan,sample,arm,book,proof,packet,shape,names)
            counts["rebound_replies"]+=1
        del book
    cards={}
    location_case=None
    conflicting=Counter()
    by_target=defaultdict(set)
    by_form=defaultdict(set)
    for entry in index.entries.values():
        form=" ".join(entry["term"].split())
        by_form[form].add((entry["kind"],entry["target"]))
        if entry["kind"]=="person":
            by_target[entry["target"]].add(form)
    for ed,key in report["books"].items():
        check()
        expected={}
        targets=defaultdict(set)
        for pos in desk.artifact(key)["positions"]:
            expected.setdefault(pos["name"],pos)
            targets[pos["name"]].add(pos["identity"])
            counts["links"]+=1
        remainder={p["id"]:p for p in expected.values()}
        rows={}
        card_counter=Counter()
        page_kwargs={"editions":[ed]}
        while True:
            result=serve("person_all",**page_kwargs)
            counts["screens"]+=1
            card_total=sum(c["reports"]+c["other"]+c["ambiguous"] for c in result["directory"])
            ensure(card_total==len(expected) and all(c["editions"]==c["works"]==1 for c in result["directory"]),
                   "out_of_scope_count")
            for row in result["hits"]:
                p=remainder.pop(row["id"])
                ensure(row["edition"]==ed and row["pairLabel"] and row["cue"],"wrong_edition")
                uid=p["uid"]
                if uid not in rows:
                    page=RevisionPage.objects.get(pk=uid,document_revision_id=guide["books"][ed]["revision"])
                    ensure(digest(page.text)==page.content_hash==p["checksum"],"stale_page")
                    rows[uid]=page.text
                text=rows[uid]
                ensure(text[p["start"]:p["end"]]==row["info"] and
                       text[p["left"]:p["right"]] in row["cue"],"incorrect_cut")
                ensure(bool(row["url"]) != bool(row["pageTarget"]),"missing_location")
                counts["positions"]+=1
                category=p["category"]
                if len(targets[p["name"]])>1:
                    category="ambiguous"
                    conflicting[" ".join(index.entries[p["term"]]["term"].split())]+=1
                    counts["identity_conflict"]+=1
                    ensure("所指待辨" in row["pairLabel"],"hidden_identity_conflict")
                else:
                    ensure("所指待辨" not in row["pairLabel"],"false_identity_conflict")
                counts[category]+=1
                if category=="report" and location_case is None:
                    start,stop,_=p["frames"][0]["spans"]["proposition"]
                    name=text[p["left"]:p["right"]]
                    phrase=text[start:stop].strip()[:18].strip()
                    if name not in text[start:stop] and len(phrase)>=4:
                        location_case=ed,name,index.entries[p["term"]]["term"],phrase,p["id"]
                card_counter[" ".join(index.entries[p["term"]]["term"].split())]+=1
            if not result["cursor"]:
                break
            ensure(result["hits"],"empty_cursor")
            cur=result["cursor"]
            page_kwargs.update(stamp=result["stamp"],cursor=[cur["ordinal"],cur["edition"]])
            if counts["screens"]%4==0:
                time.sleep(.12)
        ensure(not remainder and card_counter=={c["name"]:c["reports"]+c["other"]+c["ambiguous"]
                                                for c in result["directory"]},"incomplete_paging")
        cards[ed]=card_counter
        counts["editions"]+=1
        if counts["editions"]%10==0:
            print("checked editions",counts["editions"],"positions",counts["positions"],flush=True)
    all_cards=serve("person_all")
    total=sum(cards.values(),Counter())
    ensure(total=={c["name"]:c["reports"]+c["other"]+c["ambiguous"] for c in all_cards["directory"]},
           "wrong_card_totals")
    counts["spellings"]=len(total)
    counts["multi_work"]=sum(c["works"]>1 for c in all_cards["directory"])
    ensure(counts["positions"]==4591 and counts["links"]==4702 and
           counts["identity_conflict"]==111 and len(conflicting)==3,"unexpected_corpus")
    ensure(conflicting=={c["name"]:c["ambiguous"] for c in all_cards["directory"] if c["ambiguous"]},
           "wrong_ambiguities")
    waiting=serve("person_ambiguous")
    ensure(waiting["hits"] and all("所指待辨" in h["pairLabel"] for h in waiting["hits"]) and
           sum(int(x["info"].split()[1]) for x in waiting["shelf"])==sum(conflicting.values()),
           "wrong_conflict_view")
    for form,n in conflicting.items():
        shown=serve("person_ambiguous",query=form,expand=True)
        ensure("未扩展异名" in shown["message"] and
               [(c["name"],c["ambiguous"]) for c in shown["directory"]]==[(form,n)] and shown["hits"]
               and not serve("person_report",query=form,expand=True)["hits"],"unsafe_direct_form")
        counts["direct_conflicts"]+=1
    for forms in by_target.values():
        safe={f for f in forms if len(by_form[f])==1}
        if not safe or not forms.intersection(conflicting):
            continue
        result=serve("person_all",query=min(safe),expand=True)
        ensure("已跳过" in result["message"] and
               {c["name"] for c in result["directory"]}==safe.intersection(total),"unsafe_alias")
        counts["filtered_expansions"]+=1
    ensure(counts["filtered_expansions"]>0,"no_alias_control")
    eds=[ed for ed,c in cards.items() if c][:2]
    two=serve("person_all",editions=eds)
    ensure(cards[eds[0]]+cards[eds[1]]=={c["name"]:c["reports"]+c["other"]+c["ambiguous"]
                                        for c in two["directory"]},"two_book_counts")
    for role,label in (("person_report","发言动词"),("person_mention","姓名")):
        part=serve(role)
        ensure(part["hits"] and all(label in h["cue"] for h in part["hits"]),"missing_role")
        counts["roles"]+=1
    first=next(entry for entry in all_cards["directory"] if entry["reports"])
    named=serve("person_report",query=first["name"])
    ensure([first]==named["directory"] and named["hits"],"name_filter")
    ed,name,spelling,phrase,target=location_case
    def find(topic,within):
        response=serve("person_report",editions=[ed],query=spelling,personText=topic,withinSpeech=within)
        return {h["id"]:h for h in response["hits"]}
    ensure("范围内" in find(phrase,True)[target]["cue"] and "范围外" in find(name,False)[target]["cue"]
           and target not in find(name,True),"scope_not_applied")
    counts["phrase_boundaries"]=3
    cur=all_cards["cursor"]
    try:
        serve("person_all",editions=eds,stamp=all_cards["stamp"],cursor=[cur["ordinal"],cur["edition"]])
    except ValueError:
        counts["stale_cursor_denied"]+=1
    else:
        raise ValueError("cursor_survived_scope")
    check()
    stats={k:dict(n=len(t),p50=round(sorted(t)[ceil(.5*len(t))-1],2),
                  p95=round(sorted(t)[ceil(.95*len(t))-1],2)) for k,t in latencies.items()}
    return dict(plan=vr.PAIRED,person=desk.PERSON_INDEX,counts=dict(counts),latency_ms=stats,
                code=code,decisions_written=0)


if __name__=="__main__":
    os.umask(0o077)
    with TrialGuard(BASE,"person-bundle") as guard:
        result=audit(guard.check)
    data=json.dumps(result,sort_keys=True).encode()
    stamp=sha256(data).hexdigest()
    with (BASE/("person-bundle-"+stamp+".json")).open("xb") as f:
        f.write(data)
    print(stamp,result["counts"],result["latency_ms"])
