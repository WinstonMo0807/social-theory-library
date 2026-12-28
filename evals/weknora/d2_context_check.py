"""Read-only end-to-end checks against a built Mac candidate. Never persist quotes or search terms."""
from collections import Counter, defaultdict
from hashlib import sha256
from math import ceil
import json
import os
from pathlib import Path
import re
from statistics import median
import time
from urllib.parse import urlsplit,parse_qs

from pressure_guard import TrialGuard

BASE=Path.home()/".local/share/stl/weknora-standard/d2-20261225"
DOSSIERS="972c001f721fe5b502490ed2243b2fe79aacc077a1e3b67ff03dabaf22811905"


def require(ok):
    if not ok:
        raise ValueError("unverified desk result")


def run(check):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    import context_desk as desk
    import research_desk as app
    import blind_review
    from catalog.services.retrieval import academic_exact,locators
    from catalog.services import academic_links
    from catalog.models import EvidenceSegment,RevisionPage
    from catalog.services.knowledge_sources import digest
    bundle=Path(os.environ["ST"]).resolve()
    require(bundle.name=="Resources" and bundle.parent.parent.suffix==".app")
    modules=(app,desk,desk.ctx,desk.dossiers,desk.context_names,blind_review,academic_exact,locators,academic_links)
    require(all(Path(m.__file__).resolve().is_relative_to(bundle) for m in modules))
    code={m.__name__:sha256(Path(m.__file__).read_bytes()).hexdigest() for m in modules}
    with connection.cursor() as c:
        c.execute("SHOW transaction_read_only")
        require(c.fetchone()[0]=="on")
    users=get_user_model().objects.filter(is_active=True)
    admin=users.get(username="stl-test-admin")
    reader=users.get(username="stl-test-reader")
    snapshot=desk.artifact(desk.MANIFEST)
    data=(BASE.parent/"research-tasks-20261224"/"shelf.json").read_bytes()
    require(sha256(data).hexdigest()==snapshot["scope"])
    shelf=json.loads(data)
    editions=[r["edition"] for r in shelf["items"]]
    require(len(editions)==58 and set(editions)==set(snapshot["books"]) and str(g.pk)==shelf["generation"])
    counts=Counter()
    latency=defaultdict(list)
    seen=set()
    identities=set()
    try:
        app.serve(reader,dict(context=True,role="any"))
    except PermissionError:
        counts["reader_denied"]+=1
    else:
        raise ValueError("unprivileged read")

    def lookup(label,selected=(),role="any",q="",expand=False,prior=None):
        check()
        req=dict(context=True,role=role,query=q,expand=expand,editions=list(selected))
        if prior:
            cursor=prior["cursor"]
            req.update(cursor=[cursor["ordinal"],cursor["edition"]],stamp=prior["stamp"])
        start=time.monotonic()
        result=app.serve(admin,req)
        latency[label].append(round((time.monotonic()-start)*1000,2))
        require(len(result["shelf"])==58 and not result["blocks"] and len(result["hits"])<=desk.LIMIT)
        for hit in result["hits"]:
            ed=hit["edition"]
            require(ed in (selected or editions))
            seen.add(ed)
            source_id=hit.get("sourceID",hit["id"])
            identities.add(source_id)
            desc=snapshot["books"][ed]
            n=int(re.findall(r" · PDF (\d+)",hit["title"])[-1])
            page=RevisionPage.objects.only("text","content_hash").get(
                document_revision_id=desc["revision"],page_number=n)
            a,b=map(int,re.findall(r"\[(\d+), (\d+)\)",hit["address"])[0])
            require(page.content_hash==digest(page.text) and page.text[a:b]==hit["info"] and
                    source_id==digest([str(page.pk),page.content_hash,a,b]) and
                    hit["before"]==page.text[max(0,a-120):a] and hit["after"]==page.text[b:b+120])
            if q and not expand:
                require(q in hit["info"])
            if role=="naming":
                require(hit["wording"] in hit["info"] and hit["wording"] in hit["cue"])
                require(any(page.text[x:y]==hit["wording"] and
                            digest([desc["revision"],[(str(page.pk),l,r,digest(page.text[l:r]))]])==hit["id"]
                            for l,r,x,y,_ in desk.context_names.names(page.text)))
            elif role in desk.PAIR_MODES:
                require(hit["pairLabel"] and hit["id"]!=source_id)
            elif role!="any":
                require(desk.LABELS[role]+"「" in hit["cue"])
            counts["locations"]+=1
            if not hit["url"]:
                require(hit["pageTarget"]==dict(asset=desc["asset"],revision=desc["revision"],page=n))
                counts["without_anchor"]+=1
                counts["page_target"]+=1
                continue
            require(hit["pageTarget"] is None)
            url=urlsplit(hit["url"])
            params=parse_qs(url.query)
            require(url.scheme=="https" and url.netloc=="books.winstonmo.com" and
                    url.path=="/reader/"+desc["asset"] and params["page"]==[str(n)] and
                    params["revision"]==[desc["revision"]] and set(params)=={"anchor","page","revision"})
            seg=EvidenceSegment.objects.get(anchor_id=params["anchor"][0],page=page,order=0)
            left,right=map(int,re.findall(r"\[(\d+), (\d+)\)",hit["address"])[-1])
            require(a<=left<right<=b and seg.start<=left and right<=seg.end
                    and seg.content_hash==digest(page.text[seg.start:seg.end]))
            counts["links"]+=1
            counts["narrow_link"]+=int((left,right)!=(a,b))
        check()
        return result

    for n,ed in enumerate(editions,1):
        item=lookup("one",[ed])
        require(item["hits"])
        if n%4==0:
            time.sleep(.3)
        if n%12==0:
            print("editions",n,flush=True)
    require(seen==set(editions))
    pair=[editions[34],editions[45]]
    first=lookup("two",pair,"definition")
    second=lookup("two",pair,"definition",prior=first)
    require(all({h["edition"] for h in x["hits"]}==set(pair) for x in (first,second)))
    require(not {h["id"] for h in first["hits"]}.intersection(h["id"] for h in second["hits"]))
    try:
        lookup("wrong_scope",pair[:1],"definition",prior=first)
    except ValueError:
        counts["cursor_denied"]+=1
    else:
        raise ValueError("cross-scope cursor")
    versions=set()
    page=None
    for _ in range(5):
        page=lookup("all",role="objection",prior=page)
        versions.update(h["edition"] for h in page["hits"])
    require(len(versions)==58)
    for role in desk.ctx.ROLES:
        require(lookup("signals",role=role)["hits"])
    require(lookup("literal",pair,q="社会")["hits"])
    # Pick the first covered verified object with two unique forms. No exam or relevance target.
    words=academic_links.MentionIndex(academic_links.vocabulary({r["work"] for r in shelf["items"]}))
    require(words.fingerprint==snapshot["lexicon"])
    found=Counter()
    byte_count=0
    for edition in editions:
        check()
        source=snapshot["books"][edition]
        byte_count+=(BASE/"artifacts"/(source["key"]+".json")).stat().st_size
        part=desk.artifact(source["key"],source["body"])
        for _,_,_,row in desk.ctx.browse(part["pages"],"term",None,check):
            found.update(k for k,_,_ in row[3])
    require(sum(found.values())==snapshot["counts"]["mentions"])
    for k in sorted(found):
        term=words.entries[k]["term"]
        try:
            keys=desk.ctx.term_keys(words.entries,term,True)
        except ValueError:
            continue
        if len({words.entries[v]["term"] for v in keys if found[v]})>1:
            alias=lookup("aliases",q=term,expand=True)
            require(alias["hits"] and "已核同对象词形" in alias["message"])
            counts["alias_forms_with_locations"]=sum(found[v]>0 for v in keys)
            break
    receipts=desk.artifact(DOSSIERS)
    require(receipts["guide"]==desk.MANIFEST and receipts["code"]==code[desk.dossiers.__name__])
    expected=defaultdict(list)
    for i,key in enumerate(receipts["pages"]):
        if i%8==0:
            check()
        for example in desk.artifact(key)["samples"]:
            expected[example["pair"]["group"]].append(example["notes"])
    for mode in desk.PAIR_MODES:
        gathered=[]
        current=None
        while True:
            current=lookup(mode,role=mode,prior=current)
            require(current["hits"] and len(current["hits"])%2==0)
            gathered.extend(current["hits"])
            require(len(gathered)<=2*len(expected[mode]))
            if not current["cursor"]:
                break
            if len(gathered)%48==0:
                time.sleep(.4)
        require(len(gathered)==len({h["id"] for h in gathered})==2*len(expected[mode]))
        for i,notes in enumerate(expected[mode]):
            check()
            left,right=notes
            if mode=="other_work":
                require(snapshot["books"][left["edition"]]["work"]!=snapshot["books"][right["edition"]]["work"])
            else:
                require(left["edition"]==right["edition"] and abs(left["page"]-right["page"])>=10)
            for j,note in enumerate(notes):
                hit=gathered[2*i+j]
                require(note["edition"]==hit["edition"] and f"第 {i+1} 组" in hit["pairLabel"]
                        and words.entries[note["term"]]["term"] in hit["pairLabel"])
                desc=snapshot["books"][note["edition"]]
                page=RevisionPage.objects.only("text","content_hash").get(
                    document_revision_id=desc["revision"],page_number=note["page"])
                a,b=note["span"]
                require(hit["sourceID"]==digest([str(page.pk),page.content_hash,a,b]))
                for start,end,proof in [(*note["occurrence"],note["refs"][0]),
                                        (a,b,note["refs"][1] if len(note["refs"])>1 and
                                         note["span"]!=note["occurrence"] else note["refs"][0]),
                                        *((x,y,p) for _,p,x,y in note["cues"])]:
                    require(proof==digest([desc["revision"],[(str(page.pk),start,end,digest(page.text[start:end]))]]))
                counts["pair_sides"]+=1
        counts[mode]=len(gathered)//2
    # A vocabulary object with no required third book should remain available in both
    # the restricted and whole-library views. A single book cannot yield a cross-work pair.
    for notes in expected["other_work"]:
        key=notes[0]["term"]
        if words.entries[key]["kind"]=="work":
            continue
        two=[r["edition"] for r in notes]
        name=words.entries[key]["term"]
        sample=lookup("restricted_pair",two,"other_work",q=name,expand=True)
        require(len(sample["hits"])==2 and {h["edition"] for h in sample["hits"]}==set(two))
        require(not lookup("single_exclusion",two[:1],"other_work")["hits"])
        counts["restricted_pair"]=1
        break
    require(counts["restricted_pair"]==1)
    index_names=desk.artifact(desk.WORDING)
    sample=lookup("naming",role="naming")
    follow=lookup("naming",role="naming",prior=sample)
    require(len(sample["hits"])==len(follow["hits"])==desk.LIMIT and not
            {h["id"] for h in sample["hits"]}.intersection(h["id"] for h in follow["hits"]))
    first=sample["hits"][0]
    value=first["wording"]
    local=[first["edition"]]
    results=lookup("named_in_scope",local,"naming",q=value)
    require(all(r["wording"]==value for r in results["hits"]) and first["id"] in [r["id"] for r in results["hits"]])
    concordance=lookup("spelling",local,"any",q=value)
    require(concordance["hits"] and all(value in r["info"] for r in concordance["hits"]))
    counts["naming_frames"]=sum(len(t) for ed in editions
        for _,_,_,t in desk.artifact(index_names["books"][ed]["key"],index_names["books"][ed]["body"])["pages"])
    require(counts["naming_frames"]==index_names["counts"]["frames"])
    counts.update(distinct=len(identities),editions=len(seen),interleaved_editions=len(versions),
                  bytes=byte_count)
    check()
    return dict(guide=desk.MANIFEST,dossiers=DOSSIERS,wording=desk.WORDING,code=code,counts=dict(counts),readonly=True,
                latency_ms={k:dict(n=len(v),p50=round(median(v),2),p95=sorted(v)[ceil(len(v)*.95)-1])
                            for k,v in latency.items() if v},semantic_labels=None)


if __name__=="__main__":
    os.umask(0o077)
    with TrialGuard(BASE,"context-bundle-all") as monitor:
        result=run(monitor.check)
        monitor.check()
        blob=json.dumps(result,sort_keys=True).encode()
        stamp=sha256(blob).hexdigest()
        with (BASE/("context-bundle-"+stamp+".json")).open("xb") as stream:
            stream.write(blob)
        print(stamp,result["counts"],result["latency_ms"])
