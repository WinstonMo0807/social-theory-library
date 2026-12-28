"""Exercise the packaged local research view against the real authorized revision pages."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import os
import traceback
from time import monotonic

from pressure_guard import TrialGuard


def exercise(root,base,monitor):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import ensure,digest
    from catalog.services.academic_wiki import page_link
    import research_desk as desk
    import discourse_desk as view
    import compilation_status as status

    def check():
        monitor.check()
        if status.request(base)!="release":
            raise InterruptedError("operator")
    check()
    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and
           all(Path(m.__file__).resolve().is_relative_to(root) for m in
               (desk,view,status,view.notes,view.notes.dr)),"bundle")
    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        ensure(c.fetchone()[0]=="on","not read-only")
    users=get_user_model().objects.filter(is_active=True)
    admin=users.get(username="stl-test-admin")
    reader=users.get(username="stl-test-reader")
    data=view.read("discourse-review-1.json",view.REVIEW)
    owners={v["source"]["edition"]:v["source"] for v in data["blocks"]}
    refs={k:v for block in data["blocks"] for r in block["readings"] for k,v in r["proofs"].items()}
    stats=Counter()
    timings=[]
    all_ids=set()

    def call(user,section="all",**kwargs):
        check()
        request=dict(op="researchDesk",discourse=True,query="",editions=[],section=section)
        request.update(kwargs)
        start=monotonic()
        answer=desk.serve(user,request)
        timings.append(round((monotonic()-start)*1000))
        ensure(len(answer["shelf"])==4 and answer["stamp"]==view.REVIEW,"unexpected view")
        check()
        return answer["blocks"]

    for section in ["notes","edges","check","all"]:
        blocks=call(admin,section)
        stats[section]=len(blocks)
        for b in blocks:
            for p in b["proofs"]:
                check()
                ref=refs[p["key"]]
                segment,=ref["segments"]
                src=owners[p["edition"]]
                ensure(p["page"]==segment["page_number"] and page_link(ref)==p["url"]
                       and (ref["asset"],ref["rev"])==(src["asset"],src["rev"]),"link")
                page=RevisionPage.objects.get(document_revision_id=src["rev"],page_number=p["page"])
                ensure(digest(page.text)==page.content_hash and
                       page.text[segment["start"]:segment["end"]]==p["exact"]
                       and digest(p["exact"])==segment["content_hash"],"quote")
                stats["proofs"]+=1
                if section=="all":
                    all_ids.add(p["key"])
    expected={r["proof"] for b in data["blocks"] for s in b["readings"] for r in s["records"]
              if r["kind"]=="discourse"}
    ensure(all_ids==expected and len(all_ids)==stats["all"] and
           stats["edges"]==sum(r["kind"]=="relation" for b in data["blocks"]
              for s in b["readings"] for r in s["records"]),"lost rows")
    first=list(owners)[:2]
    for group in (first[:1],first):
        result=call(admin,editions=group)
        ensure({p["edition"] for b in result for p in b["proofs"]}==set(group),"scope")
        stats["scoped"]+=1
    text=result[0]["proofs"][0]["exact"]
    selected=call(admin,query=text)
    ensure(selected and all(text in b["proofs"][0]["exact"] for b in selected),"literal")
    for user,fields,error in [(reader,{},PermissionError),(admin,{"confirm":"no"},ValueError),
            (admin,{"editions":list(owners)[:3]},ValueError),(admin,{"editions":["missing"]},ValueError),
            (admin,{"section":"publish"},ValueError)]:
        try:
            call(user,**fields)
        except error:
            stats["denied"]+=1
        else:
            raise ValueError("not rejected")
    return dict(review=view.REVIEW,bundle=root.parents[2].name,stats=dict(stats),open_ms=timings,writes=0)


def main():
    base=Path.home()/".local/share/stl/weknora-standard/d2-20261225"
    with TrialGuard(base,"discourse-bundle") as monitor:
        result=exercise(Path(os.environ["ST"]).resolve(),base,monitor)
    raw=json.dumps(result,sort_keys=True).encode()
    key=sha256(raw).hexdigest()
    with (base/("discourse-bundle-"+key+".json")).open("xb") as out:
        out.write(raw)
    print(key,result)


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)
