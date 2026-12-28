"""Exercise the signed package's independent first-reading path. All writes intercepted in memory."""
from collections import Counter
import json
import os
from pathlib import Path
from time import time_ns,sleep
import traceback
from unittest.mock import patch
from pressure_guard import TrialGuard


def run(base,guard):
    from readonly import g
    from d2_desk_decode import decode
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import digest,ensure
    import research_desk as desk, voice_review as review, compilation_status as status, voice_scope_desk as view

    root=Path(os.environ["ST"]).resolve()
    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and
           all(Path(m.__file__).resolve().is_relative_to(root) for m in (desk,review,status,view)),"package")
    with connection.cursor() as c:
        c.execute("SHOW transaction_read_only")
        ensure(c.fetchone()[0]=="on","db")
    def check():
        guard.check()
        if status.request(base)!="release":
            raise InterruptedError

    check()
    active=get_user_model().objects.filter(is_active=True)
    admin=active.get(username="stl-test-admin")
    reader=active.get(username="stl-test-reader")
    schedule=view.read("voice-scope-1/readings.json",view.READINGS)
    samples=schedule["samples"]
    real=status.last
    memory={}
    counts=Counter()
    seen=set()
    before={p.name for p in base.glob("voice-first-*.jsonl")}
    def record(path,row):
        ensure(path.parent==base and path.name.startswith("voice-first-") and not path.exists()
               and path not in memory and row["state"]=="individual" and row["adjudicated"] is False
               and row["plan"]==view.READINGS and "literal" not in row,"write")
        memory[path]=row
    def read(path):
        return memory[path] if path in memory else real(path)
    def call(user=admin,**kw):
        check()
        result=desk.serve(user,dict(op="researchDesk",voiceSample=True,scopeReview=True,**kw))
        decode(result,voice=True)
        check()
        counts.update(decoded=1)
        return result
    def denied(*args,**kw):
        size=len(memory)
        try:
            call(*args,**kw)
        except (PermissionError,ValueError):
            ensure(len(memory)==size,"wrote_on_error")
            counts.update(rejected=1)
            return
        raise ValueError("allowed")
    with patch.object(review,"record_first",side_effect=record),patch.object(status,"last",side_effect=read),\
            patch.object(review,"last",side_effect=read):
        denied(reader)
        for kw in ({"index":-1},{"index":len(samples)},{"index":True},{"query":"x"},{"paired":True}):
            denied(**kw)
        with patch.object(view,"READINGS","0"*64):
            denied()
        examined=set()
        for i,s in enumerate(samples):
            if s["edition"] in seen and s["group"] in examined:
                continue
            data=call(index=i)
            ensure(len(samples)==data["total"] and data["index"]==i and not data["saved"] and
                   not data["scopeReport"] and not data["labels"] and not data["people"] and
                   not data["alternative"] and not data["model"] and not data["basis"] and
                   "group" not in data and "source" not in data,"unblinded")
            target=data["pageTarget"]
            n,x,y=s["spans"][0]
            page=RevisionPage.objects.get(document_revision_id=target["revision"],page_number=n)
            ensure(digest(page.text)==page.content_hash and target["page"]==n and page.text[x:y]==data["exact"],
                   "original")
            seen.add(s["edition"])
            counts.update(sampled=1)
            if s["group"] not in examined:
                word=next(data["exact"][k:k+3] for k in range(len(data["exact"])-2)
                          if data["exact"][k:k+3].isalpha() and
                          data["exact"].find(data["exact"][k:k+3])==data["exact"].rfind(data["exact"][k:k+3]))
                labels={k:options[-1] for k,options in data["choices"].items()}
                decision=dict(labels,id=data["id"],page=True,seconds=2,limit=-1,speaker="literal",literal=word)
                denied(decision=decision)
                for change in (dict(id="foreign"),dict(literal="∎∎"),dict(seconds=0),
                               dict(page=False),dict(speaker="range-0-3"),dict(limit=999)):
                    denied(index=i,decision=dict(decision,**change))
                if s["group"]!="explicit":
                    decision.pop("literal")
                    decision["speaker"]="0" if s["group"]=="unmarked" else "unresolved"
                value=call(index=i,decision=decision)
                ensure(value["scopeReport"] and value["saved"] and value["recorded"]==len(memory) and
                       value["labels"].get("literal")==decision.get("literal"),"no_comparison")
                ensure(value==call(index=i) and value==call(index=i,decision=decision),"changed")
                denied(index=i,decision=dict(decision,seconds=3))
                examined.add(s["group"])
            if not len(seen)%4:
                print("read",len(seen),counts["sampled"],flush=True)
                sleep(.12)
        pending=call()
        ensure(not pending["saved"] and pending["recorded"]==len(memory)==len(examined)==3 and
               len(seen)==schedule["editions"],"progress")
        counts.update(books=len(seen),simulated=len(memory))
        ensure(not set(memory).intersection(base.glob("voice-first-*.jsonl")),"persistence")
    ensure(before=={p.name for p in base.glob("voice-first-*.jsonl")},"real_receipts_changed")
    result=dict(source=view.READINGS,counts=dict(counts),human_grades=0,state="in_memory_simulation")
    check()
    with (base/("scope-review-mac-"+str(time_ns())+".json")).open("x") as f:
        json.dump(result,f)
        print(Path(f.name).name,result,flush=True)


if __name__=="__main__":
    base=Path.home()/".local/share/stl/weknora-standard/d2-20261225"
    try:
        with TrialGuard(base,"scope-review") as m:
            run(base,m)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)
