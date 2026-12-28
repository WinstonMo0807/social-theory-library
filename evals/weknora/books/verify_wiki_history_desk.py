"""Measure Mac bridge history reads on existing receipts. No pilot start, authentication or model."""
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch


def preserved():
    from d2_bound_service import LIVE
    from d2_discourse_plan import valid
    from resource_cycle import inactive
    sys.path.insert(0,str(LIVE))
    try:
        from deploy import binary, backup, server, old, new, config
        valid(inactive() and binary(backup)==old and binary(server)==new and
              config()==json.loads((LIVE/"confinement.json").read_bytes()),"pilot_not_restored")
    finally:
        sys.path.pop(0)


def controls(review, admin, reader, req):
    from d2_discourse_plan import valid
    def denied(who, request, error=ValueError):
        try:
            review.inspect(who,request)
        except error:
            return
        raise RuntimeError("unexpected_access")

    denied(reader,req,PermissionError)
    denied(admin,dict(req,slug="foreign"))
    with patch.object(review,"last",return_value={"checkpoint":"changed"}):
        prior = review.inspect(admin,req)
        valid(not prior["matched"] and not prior["kb"] and not prior["slug"],"stale_link")
    with patch.object(review,"journal",side_effect=ValueError("unverified")):
        denied(admin,req)
    with patch.object(review,"current_page",return_value=False):
        held=review.inspect(admin,req)
        valid(not held["matched"] and not held["kb"] and not held["slug"],"unverified_link")
    import compiled_sources_desk as current
    with patch.object(current,"eligible",return_value=set()):
        held=review.inspect(admin,req)
        valid(not held["matched"] and not held["kb"] and not held["slug"],"held_input")
    with patch.object(current,"current_operator",side_effect=[admin,PermissionError()]):
        denied(admin,req,PermissionError)
    actual = review.live_scope
    def changed(user,editions):
        who,statuses,scope = actual(user,editions)
        return who,statuses,[dict(scope[0],revision="changed")]
    with patch.object(review,"live_scope",side_effect=changed):
        denied(admin,req)
    calls = []
    def replaced(user,editions):
        calls.append(1)
        return (actual if len(calls)==1 else changed)(user,editions)
    with patch.object(review,"live_scope",side_effect=replaced):
        denied(admin,req)
        valid(len(calls)==2,"scope_recheck")


def perform(check,store):
    from d2_bound_service import ROOT
    from d2_four import summary
    from resource_cycle import host, inactive, wk
    from scholar.edition_trial import key, sha, valid
    from django.contrib.auth import get_user_model
    from django.db import connection
    import wiki_review_desk as review

    with connection.cursor() as cursor:
        cursor.execute("show transaction_read_only")
        valid(cursor.fetchone()[0]=="on","db_not_read_only")
    check()
    preserved()
    admin,reader=(get_user_model().objects.get(username="stl-test-"+k,is_active=True) for k in ("admin","reader"))
    request={"op":"wikiHistory"}
    samples=[]
    elapsed=[]
    expected=None
    previous=host.sample({})
    usage=(ROOT/"usage.jsonl").stat().st_size
    for phase in ("before","reading","after"):
        for _ in range(6):
            check()
            time.sleep(1)
            check()
            valid(inactive(),"unexpected_service")
            if phase=="reading":
                start=time.monotonic()
                reply=review.inspect(admin,request)
                elapsed.append(round((time.monotonic()-start)*1000,2))
                if expected is None:
                    expected=reply
                    valid(reply["versions"]==11 and reply["exerciseVersion"]==10 and
                          reply["scopeLinks"]>0 and reply["sharedGroups"]>0 and
                          reply["links"]>reply["exerciseLinks"] and reply["matched"] and
                          reply["kb"]==wk.snapshot()["links"]["wiki"]
                          and reply["slug"].startswith("stl-d2-auto-") and not reply["live"]
                          and not reply["publication"] and type(reply["at"]) in (float,int),"wrong_history")
                valid(reply==expected,"changed_receipt")
            previous=host.sample(previous)
            valid(previous["pressure"]=="normal" and previous["swap"] is not None,"no_host_measure")
            samples.append(dict(at=previous["at"],phase=phase,metrics=host.public_metrics(previous)))
    check()
    controls(review,admin,reader,request)
    preserved()
    check()
    valid((ROOT/"usage.jsonl").stat().st_size==usage,"model_activity")
    timings=summary(elapsed)
    report=dict(receipt=key(expected),proof=review.PROOF,desk=sha(Path(review.__file__)),
                swift=sha(Path(review.__file__).parent/"Sources/WeKnora.swift"),
                probe=sha(Path(__file__)),elapsed_ms=elapsed,summary=timings,samples=samples,controls=9,
                models=0,production=False,online=False,native_ui=False)
    identity=key(report)
    store.put(identity,report)
    valid(store.get(identity)==report,"receipt_mismatch")
    print("offline",identity,"ms",timings,"observations",elapsed,flush=True)
    print("audit",{k:v for k,v in expected.items() if k not in ("caption","kb","slug")})
    for phase in ("before","reading","after"):
        batch=[x["metrics"] for x in samples if x["phase"]==phase]
        print(phase,{name:summary([round(s[name]/unit,2) for s in batch if s[name] is not None])
                      for name,unit in (("cpu",1),("memory",2**20),("swap",2**20))})


if __name__=="__main__":
    from scholar.edition_trial import StrictProbe,session
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("wiki-offline-history",False,perform))
