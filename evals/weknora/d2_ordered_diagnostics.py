"""Compare control variants, with separate denominators for base and unseen invented examples."""
from argparse import ArgumentParser
from collections import Counter
from time import time_ns

from d2_ordered_controls import assess, challenge, verify, MODEL, BASE, guarded, safe, valid, fetch,key
from d2_voice_scope import freeze


def analyze(rv,store,info,legacy,check):
    groups={}
    for n,(case,second,inverse,req,mapping,*_) in enumerate(challenge(rv,MODEL,legacy)):
        check()
        record=store.get(req[0])
        result=rv.decode(req,mapping,MODEL,record)
        trial=info["trials"][n]
        valid(trial[:5]==[req[0],key(record),case,int(second),int(inverse)],"different_case")
        data=trial[-1]
        name="base" if n<24 else "additional"
        group=groups.setdefault(name,dict(scores=Counter(),order=Counter(),predicted=Counter(),cases={}))
        score=group["scores"]
        score.update(total=1,exact=int(all(data.values())))
        for label,ok in data.items():
            score.update({label:int(ok),label+"_total":1})
        group["predicted"][result["grade"]]+=1
        for label,bit in [("second",second),("inverse",inverse)]:
            group["order"].update({label+str(int(bit))+"_"+k:int(bool(data[k]))
                                   for k in ("role","unrelated","grade")})
        group["cases"].setdefault(case,{})[int(second)*2+int(inverse)]=(
            result["grade"],result["roles"][str(1+second)],result["roles"][str(2-second)],
            result["voice"],result["stance"])
    for group in groups.values():
        score=group["scores"]
        for rows in group.pop("cases").values():
            valid(rows.keys()==set(range(4)),"missing_permutation")
            score.update(stable_grade=int(len({v[0] for v in rows.values()})==1),
                         stable_evidence=int(len({v[:3] for v in rows.values()})==1),sets=1)
            for label,pairs in [("order",[(0,2),(1,3)]),("code",[(0,1),(2,3)])]:
                for a,b in pairs:
                    score.update({label+"_grade_flip":int(rows[a][0]!=rows[b][0]),
                                  label+"_role_flip":int(rows[a][1]!=rows[b][1]),
                                  label+"_distractor_flip":int(rows[a][2]!=rows[b][2]),
                                  label+"_voice_flip":int(rows[a][3]!=rows[b][3]),
                                  label+"_stance_flip":int(rows[a][4]!=rows[b][4]),
                                  label+"_pairs":1})
    return groups


def report(check,store,args):
    from catalog.services.retrieval import ordered_review as rv
    first=fetch(store,args.baseline)
    valid(assess(rv,MODEL,lambda req:store.get(req[0]),legacy=True)==first,"baseline")
    verify(rv,check,store,args.current)
    second=fetch(store,args.current)
    old=analyze(rv,store,first,True,check)
    new=analyze(rv,store,second,False,check)
    for arm,group in [("previous",old["base"]),*new.items()]:
        print(arm,dict(group["scores"]),dict(group["predicted"]),flush=True)
    receipt=dict(previous=args.baseline,current=args.current,old=old,new=new,state="synthetic_only")
    path=BASE/("control-diagnostics-"+str(time_ns())+".json")
    check()
    print(path.name,freeze(path,receipt),flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("baseline")
    cli.add_argument("current")
    args=cli.parse_args()
    safe(lambda:guarded("ordered-diagnostics",lambda check,store:report(check,store,args)))
