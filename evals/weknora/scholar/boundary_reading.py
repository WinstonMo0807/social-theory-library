"""Read-through of rank 1–3 in a *completed* study. No prompts, votes or text in receipts."""
from argparse import ArgumentParser
from collections import Counter
from math import ceil
from pathlib import Path
from statistics import median
from time import monotonic, sleep
from unittest.mock import patch

from contexts import preflight
from scholar import edition_grade as grade, research_inquiry as fifth, theory_receipts
from scholar.edition_trial import key, locked, session, sha, valid, StrictProbe

FOUR = "df32a5b00feb99d3f968d0d82559d1d349ed9a3c9ea6aa90250d69eeefd001d9"
FIVE_PLAN = "cb5a66146093322da51f2291b040078ad5ecd8d2dc74b55b3cc8e6469a9090c8"
ARMS = ("A","B","C","D","D2")


def controls(records):
    """One request per distinct source anchor. No ranks in what the reader receives."""
    selected = {}
    for record in records.values():
        valid(set(record["arms"]) == set(ARMS),"unmatched_groups")
        for ids in record["arms"].values():
            valid(len(ids)==len(set(ids))<=20, "invalid_ranking")
            for uid in ids[:3]:
                ref = record["refs"][uid]
                valid(len(ref["segments"])==1 and ref==selected.setdefault(ref["anchor"],ref),
                      "ambiguous_origin")
    return selected


def stripped(ref, view):
    """Discard the book text. Keep only verified original positions and their identity."""
    from catalog.services.knowledge_sources import digest
    proof = view["evidence"]
    source, = ref["segments"]
    valid(view["anchor_id"]==ref["anchor"] and view["status"]=="context_only"
          and view["requires_review"] is True and proof["edition"]==ref["edition"]
          and proof["asset"]==ref["asset"] and proof["rev"]==ref["revision"],
          "cross_source")
    unshown = False
    overlap = []
    parts = []
    for part, segment in zip(proof["segments"],view["segments"],strict=True):
        n,a,b = part["page_number"],part["start"],part["end"]
        valid(part.items() <= segment.items() and len(segment["exact"])==b-a>0
              and digest(segment["exact"])==part["content_hash"],"changed_quote")
        if n==source["page_number"] and a<source["end"] and source["start"]<b:
            left,right = max(a,source["start"]),min(b,source["end"])
            valid(segment["exact"][left-a:right-a].strip(),"whitespace_only")
            overlap.append([n,left,right])
        if n!=source["page_number"] or a<source["start"] or b>source["end"]:
            unshown=True
        parts.append({k:part[k] for k in ("page_number","start","end","content_hash")})
    valid(unshown and overlap==[view["overlap"]],"not_a_continuation")
    return dict(edition=ref["edition"],asset=ref["asset"],revision=ref["revision"],
                id=proof["id"],segments=parts)


def count(refs, ids, opens):
    from scholar.exit_coverage import intervals, subtract, length
    original = intervals(refs[k] for k in ids[:3])
    top = intervals(refs[k] for k in ids)
    seen = {}
    supplemented = 0
    for k in ids[:3]:
        rows = opens[refs[k]["anchor"]]
        supplemented += int(bool(rows))
        for p in rows:
            valid(p==seen.setdefault(p["id"],p),"changed_evidence")
    extra = subtract(intervals(seen.values()),original)
    unseen = subtract(extra,top)
    gained, novel = length(extra), length(unseen)
    valid(0<=novel<=gained, "invalid_union")
    return Counter(questions=1,hits=len(ids[:3]),extended=supplemented,distinct=len(seen),
                   cross=sum(len(p["segments"])>1 for p in seen.values()),first=length(original),
                   extra=gained,outside=novel,more=int(gained>0),beyond=int(novel>0))


def inspect(check,store,args):
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services.retrieval import sentence_return as sr
    from d2_ordered_read import SHELF,FOLDER,fetch
    from d2_assess import ARMS as graded_arms
    from research_tasks import address
    from scholar import exit_coverage as metric
    from d2_scholar_plan import desk
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()==("on",),"not_readonly")
    baseline = args.study==4
    folder = fifth.PREVIOUS[-1][0] if baseline else fifth.ROOT
    stamp = theory_receipts.PLAN if baseline else FIVE_PLAN
    exposure = FOUR if baseline else args.exposure
    valid((baseline and args.exposure is None) or
          (not baseline and exposure and len(exposure)==64),"exposure_required")
    valid(set(graded_arms)==set(ARMS),"wrong_arms")
    desk.verify_directory(folder)
    summary = locked(folder/"exposure.json",exposure)
    valid(summary["plan"]==stamp and len(set(summary["results"]))==len(summary["results"])==2,
          "not_complete")
    # Existing grader revalidates both seals, 48 answers, exact original positions and the mask.
    with patch.multiple(grade,ROOT=folder,EXPOSURE=exposure),patch.object(grade.review,"ROOT",folder),\
            patch.object(grade.trial,"ROOT",folder):
        report,plan,pool,records,_,_,_,items,access,current,watch,_ = grade.reopen(check,store)
    valid(summary==report and len(records)==48 and len(items)==58,"wrong_study")
    hypotheses = locked(folder/"hypotheses.json",plan["labels"])
    user = get_user_model().objects.get(username="stl-test-reader",is_active=True)
    manifest = locked(FOLDER/"shelf.json",SHELF)
    valid(manifest["index"].keys()=={v["edition"] for v in items},"wrong_scope")
    known = controls(records)
    def signature():
        return key([SHELF,stamp,exposure,*(sha(Path(p)) for p in
            (__file__,sr.__file__,sr.reading_queue.cr.__file__,grade.__file__,metric.__file__))])
    code = signature()
    opened, receipts, elapsed = {}, {}, []
    cache = None
    fresh = 0
    for n,(anchor,ref) in enumerate(sorted(known.items(),key=lambda item:(item[1]["edition"],item[0])),1):
        watch()
        ed = ref["edition"]
        if cache!=ed:
            current()
            idx = manifest["index"][ed]
            queue = fetch(store,idx["queue"])
            atlas = fetch(store,queue["atlas"])
            cache = ed
        uid = key([code,str(user.pk),ref,idx])
        row = store.get(uid)
        if row is None:
            start=monotonic()
            views = sr.read(user,ed,[anchor],atlas,queue,watch)
            ms = round((monotonic()-start)*1000,2)
            valid(list(views)==[anchor],"unmatched_anchor")
            data = [stripped(ref,v) for v in views[anchor]]
            row = dict(uid=uid,proofs=data,ms=ms)
            fresh += 1
        # Reuse only after renewed active reader and anchor checks, even for an empty supplement.
        actor,_,_,locators = sr.locate(user,ed,[anchor],watch)
        valid(actor==str(user.pk) and address(locators[anchor])==ref
              and row["uid"]==uid and len(row["proofs"])<=2,"changed_anchor")
        watch()
        valid(signature()==code,"different_program")
        store.put(uid,row)
        valid(store.get(uid)==row,"missing_readback")
        receipts[anchor] = key(row)
        opened[anchor] = row["proofs"]
        elapsed.append(row["ms"])
        if n%16==0:
            print("read",n,"of",len(known),flush=True)
            sleep(.35)
    current()
    valid(opened.keys()==known.keys() and records.keys()==hypotheses.keys(),"incomplete")
    groups = {group:{arm:Counter() for arm in ARMS} for group in ("main","variants","negative")}
    for qid,record in records.items():
        label = hypotheses[qid]
        group = "variants" if label["parent"] else ("main" if label["catalogue_hypotheses"] else "negative")
        for arm,ids in record["arms"].items():
            groups[group][arm].update(count(record["refs"],ids,opened))
    valid(all({row["questions"] for row in groups[g].values()}=={n}
              for g,n in (("main",38),("variants",8),("negative",2))),"wrong_counts")
    current()
    data = dict(protocol=code,groups=groups,receipts=receipts,extra_model_calls=0,
                unique=len(known),p50=median(elapsed),p95=sorted(elapsed)[ceil(.95*len(elapsed))-1],
                academic_scores=None,publication=False,reranked=False)
    result = key(data)
    store.put(result,data)
    valid(store.get(result)==data,"no_report")
    print("sealed-context",result,data["unique"],fresh,data["p50"],data["p95"],flush=True)
    for arm in ARMS:
        print(arm,dict(groups["main"][arm]),flush=True)


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("--study",type=int,choices=(4,5),required=True)
    parser.add_argument("--exposure")
    args=parser.parse_args()
    preflight.main(False)
    with patch.multiple(session,Probe=StrictProbe,TrialGuard=fifth.StudyGuard):
        session.safe(lambda:session.protected("context-after-study-"+str(args.study),False,
                                               lambda check,store:inspect(check,store,args)))
