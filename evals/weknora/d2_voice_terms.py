"""Same controls and same four original sections. Only supplied labels and output vocabulary change."""
import argparse
import json
from pathlib import Path

from d2_discourse import Reader
from d2_dense import locked
from d2_discourse_plan import MODEL, PILOT, ROOT, guarded, pilot_part
from d2_reading_ledger import PILOT_SHA, PLAN
from d2_voice_probe import FIXTURE, CELLS
from d2_work import volume
from d2_prefix import safe
from d2_unseen import key, sha, valid, freeze, shelf

REAL = "5546cabda13f41b7cc5ac82c7590ee1040f82d5ecab7efc39556be6dbc048226"
CONTROL = "1e4e535fc4ba538a545a8bf6ec1fb2a0d3ba338374ef28b4913b6e32ac772455"


def execute(check,store,batches):
    from catalog.services.retrieval import voice_terms as vt
    dr = vt.vp.dr
    earlier = locked(ROOT/"voice-sources-answers-1.json",REAL)
    control = locked(ROOT/"voice-isolation-1.json",CONTROL)
    valid(key(FIXTURE)==control["fixture"] and [list(x) for x in CELLS]==control["cells"],"different_controls")
    plan = locked(ROOT/"plan.json",PLAN)
    pilot = locked(ROOT/"pilot.json",PILOT_SHA)
    stamp = freeze(ROOT/"words-plan-1.json",dict(protocol=vt.VERSION,model=MODEL,real=REAL,control=CONTROL,
        code=[sha(Path(f)) for f in (__file__,vt.__file__,vt.vp.__file__,dr.__file__)]))
    print("plan",stamp,flush=True)
    reader = Reader(check,store,batches)
    receipts = []
    def ask(body,invert,source,current):
        prompt,req,shape = vt.render(body,invert)
        token = key([stamp,source,prompt,json.dumps(req,ensure_ascii=False),shape])
        answer = reader.ask("voice-terms",token,prompt,req,shape,current,
                            limit=680 if source=="synthetic" else 390)
        if not answer:
            return None
        receipts.append([token,key(answer)])
        return vt.decode(body,invert,answer["reply"])
    try:
        simulated = []
        for reverse,invert in CELLS:
            rows = FIXTURE[::-1] if reverse else FIXTURE
            body = dict(before="",after="",focus=[[n,1,s] for n,(s,_,_) in enumerate(rows,1)])
            reply = ask(body,invert,"synthetic",check)
            if reply is None:
                return print("partial",len(receipts))
            simulated.append(reply)
        items, access, scope = shelf(check)
        original, swapped, codes, changes = [],[],[],[]
        for order,(n,pin) in enumerate(earlier["receipts"]):
            row = store.get(pin)
            valid(key(row)==pin and row["plan"]==earlier["plan"] and n==PILOT[order],"drift")
            book,parts = volume(items[n-1],access,store,check,scope)
            i = next(v[1] for v in pilot["receipts"] if v[0]==n)
            section = pilot_part(dr,store,plan,n,book,parts,i)[0]
            ref = dr.identity(section,book,parts["parts"][i],MODEL)
            valid(ref==row["section"] and row["snapshot"]==book.snapshot,"section")
            _, proofs = dr.prepare(book,parts,i)
            result = {}
            for invert in ([True,False] if order%2 else [False,True]):
                choice = ask(section,invert,ref,scope)
                if choice is None:
                    return print("partial",len(receipts))
                result[invert] = choice
            for slot,(sid,_,text),a,b in zip(row["slots"],section["focus"],result[False],result[True],strict=True):
                valid(slot["source"]==proofs[sid]["id"] and book.verify(proofs[sid])==[text],"different_source")
                original.append(a)
                swapped.append(b)
                codes.append(slot["options"])
                changes.append([slot["source"],a,b])
            scope()
    finally:
        reader.finish()
    scope()
    replies = freeze(ROOT/"words-replies-1.json",dict(plan=stamp,requests=receipts,observations=changes))
    synthetic = [vt.differences(values,[list(item[1:]) for item in (FIXTURE[::-1] if flip else FIXTURE)])
                 for values,(flip,_) in zip(simulated,CELLS,strict=True)]
    report = dict(answers=replies,synthetic=synthetic,real=vt.differences(original,swapped),
                  letters=vt.differences([v[0] for v in codes],[v[1] for v in codes]),
                  authoritative=False, human_review=None)
    print(freeze(ROOT/"words-1.json",report),report,flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--batches",type=int,choices=range(4),default=0)
    args = parser.parse_args()
    safe(lambda:guarded("voice-terms",lambda check,store:execute(check,store,args.batches)))
