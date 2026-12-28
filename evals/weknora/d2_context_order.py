"""Post-hoc 2x2 diagnosis. Keep earlier answers, texts, model and scoring fixed."""
from argparse import ArgumentParser
from collections import Counter
from types import SimpleNamespace

from d2_context_controls import MODEL,BASE,Reader,guarded,safe,key,valid,desk,verify,plans,fetch

LOG="context-order.status.jsonl"


def mixed(cr,order,code):
    req,(_,_,labels)=order
    other,(roles,voices,_)=code
    content=dict(req[2],作用表=other[2]["作用表"],发言表=other[2]["发言表"])
    valid(req[1]==other[1] and req[3:]==other[3:] and req[2]["原句"]==other[2]["原句"]
          and req[2]["旁句号"]==other[2]["旁句号"],"different_input")
    # Source and schema identical to the originals. Only the option mapping changes.
    sample=SimpleNamespace(snapshot=key(["invented",[line for i,line in content["原句"]]]))
    prompt=cr.oc.cr.rv.call(sample,MODEL,["mixed-1",req[0],other[0]],req[1],content,req[3],req[4])
    return prompt,(roles,voices,labels)


def measure(cr,reader,store,check):
    results={}
    scores={k:Counter() for k in ("00","01","10","11")}
    changes={k:Counter() for k in ("order","code")}
    stable=Counter()
    for name,truth,pair in plans(cr,MODEL):
        arms={}
        for a in (0,1):
            for b in (0,1):
                check()
                tag=str(a)+str(b)
                plan=pair[a] if a==b else mixed(cr,pair[a],pair[b])
                req=plan[0]
                answer=store.get(req[0]) if a==b else reader.ask("context-order",*req[:4],check,req[4])
                if answer is not None:
                    arms[tag]=[req[0],key(answer),cr.decode(plan,MODEL,answer)]
        results[name]=arms
        if len(arms)<4:
            continue
        for i,expected in enumerate(truth):
            p={k:v[2][i] for k,v in arms.items()}
            for tag,(role,voice) in p.items():
                scores[tag].update(n=1,role=int(expected[0]==role),voice=int(expected[1]==voice),
                    both=int((role,voice)==expected),
                    spurious=int(expected[0]=="other" and role not in ("other","unclear")),
                    miss=int(expected[0] not in ("other","unclear") and role in ("other","unclear")))
            for j in ("0","1"):
                for effect,left,right in (("order","0"+j,"1"+j),("code",j+"0",j+"1")):
                    changes[effect].update(n=1,role=int(p[left][0]!=p[right][0]),
                        voice=int(p[left][1]!=p[right][1]),any_change=int(p[left]!=p[right]))
            stable.update(n=1,role=int(len({v[0] for v in p.values()})==1),
                          voice=int(len({v[1] for v in p.values()})==1),
                          all_correct=int(all(tuple(v)==expected for v in p.values())))
    return dict(answers=results,scores={k:dict(c) for k,c in scores.items()},
                changed={k:dict(c) for k,c in changes.items()},stable=dict(stable))


def run(check,store,args):
    from catalog.services.retrieval import context_reading as cr
    baseline=verify(cr,store,args.controls,check)
    reader=Reader(check,store,args.batches)
    try:
        data=measure(cr,reader,store,check)
    finally:
        reader.finish()
    check()
    report=dict(controls=args.controls,model=MODEL,state="diagnostic_only",**data)
    stamp=key(report)
    if args.verify:
        valid(not args.batches and args.verify==stamp==desk.last(BASE/LOG)["checkpoint"] and
              report==fetch(store,stamp),"changed_design")
    else:
        store.put(stamp,report)
        if data["stable"].get("n")==baseline["items"] and desk.last(BASE/LOG).get("checkpoint")!=stamp:
            desk.append(BASE,LOG,dict(checkpoint=stamp,state="diagnostic_only",controls=args.controls))
    print(stamp,data["scores"],data["changed"],data["stable"],flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("controls")
    parser.add_argument("--batches",type=int,default=0,choices=range(7))
    parser.add_argument("--verify")
    args=parser.parse_args()
    valid(not (args.verify and args.batches),"verify_only")
    safe(lambda:guarded("context-order",lambda check,store:run(check,store,args)))
