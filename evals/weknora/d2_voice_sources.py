"""Compare two code assignments on frozen real passages. Not a blind set or a scholarly grade."""
import argparse
import json
from collections import Counter
from pathlib import Path

from d2_dense import locked
from d2_discourse import Reader
from d2_discourse_choices import request
from d2_discourse_plan import MODEL, PILOT, ROOT, guarded, pilot_part
from d2_prefix import safe
from d2_reading_ledger import PILOT_SHA, PLAN
from d2_unseen import valid, shelf, key, sha, freeze
from d2_work import volume

PREVIOUS = "090023f688ce4101a81b18420f74cabf291d9e6a07fb127ab5edfa15abec83a4"


def execute(check,store,batches):
    from catalog.services.retrieval import voice_probe as vp, discourse_reading as dr
    study = locked(ROOT/"multi.json",PREVIOUS)["sample"]
    base = locked(ROOT/"pilot.json",PILOT_SHA)
    scheduled = locked(ROOT/"plan.json",PLAN)
    plan = dict(model=MODEL,pilot=PILOT_SHA,plan=PLAN,previous=PREVIOUS,mode="compact",
                code=[sha(Path(p)) for p in (__file__,vp.__file__,dr.__file__)],books=list(PILOT))
    pin = freeze(ROOT/"voice-sources-1.json",plan)
    print("design",pin,flush=True)
    reader = Reader(check,store,batches)
    totals = Counter()
    try:
        items,access,scope = shelf(check)
        receipts = []
        for order,n in enumerate(PILOT):
            book,parts = volume(items[n-1],access,store,check,scope)
            i = next(row[1] for row in base["receipts"] if row[0]==n)
            body = pilot_part(dr,store,scheduled,n,book,parts,i)[0]
            part = parts["parts"][i]
            original = dr.identity(body,book,part,MODEL)
            _,proofs = dr.prepare(book,parts,i)
            prior = []
            for visible in (False,True):
                expected = study["entries"][2*order+int(visible)]
                valid(store.get(expected[0]) is not None,"missing_earlier_answer")
                receipt,rows = request(Reader(check,store,0),dr,body,original,scope,visible,
                                       None if visible else original)
                valid(receipt==expected,"changed_protocol")
                prior.append([[v["声音"],v["极性"]] for v in rows])
            coded, answers = {}, []
            for invert in ([True,False] if order%2 else [False,True]):
                prompt,payload,shape = vp.render(body,"compact",invert)
                handle = key([pin,original,book.snapshot,part["proof"],prompt,
                              json.dumps(payload,ensure_ascii=False),shape])
                answer = reader.ask("voice-sources",handle,prompt,payload,shape,scope,limit=390)
                if answer is None:
                    print("partial",order,len(answers),flush=True)
                    return
                coded[invert] = vp.decode(body,"compact",invert,answer["reply"])
                answers.append([handle,key(answer)])
            evidence = []
            for pos,(sid,_,text) in enumerate(body["focus"]):
                ref = proofs[sid]
                valid(book.verify(ref)==[text], "quote_changed")
                labels = [coded[k][str(sid)] for k in [False,True]]
                old = [p[pos] for p in prior]
                a,b = labels
                totals.update(sentences=1,voice_stable=int(a[0]==b[0]),polarity_stable=int(a[1]==b[1]),
                              stable=int(a==b),stable_known=int(a==b and "未明" not in a),
                              prior_match=int(a==b==old[1]),all_match=int(a==b==old[0]==old[1]),
                              unknown_first=int("未明" in a),unknown_second=int("未明" in b))
                evidence.append(dict(source=ref["id"],slot=sid,prior=old,options=labels,review_required=True,
                                     conflict=not (a==b==old[0]==old[1]),retrieval_eligible=False,
                                     publication_eligible=False))
            scope()
            report = dict(plan=pin,snapshot=book.snapshot,part=part["proof"],section=original,
                          answers=answers,slots=evidence,human_review=None)
            store.put(key(report),report)
            receipts.append([n,key(report)])
    finally:
        reader.finish()
    scope()
    valid(totals["sentences"]==study["summary"][0]["n"],"different_sample")
    sig = freeze(ROOT/"voice-sources-answers-1.json",dict(plan=pin,receipts=receipts,totals=dict(totals)))
    print("rebound",sig,dict(totals),flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--batches",type=int,choices=range(3),default=0)
    opts = parser.parse_args()
    safe(lambda:guarded("voice-sources",lambda check,store:execute(check,store,opts.batches)))
