"""Predeclare paired synthetic controls. Keep raw predictions and source proposals separate."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from d2_inquiry import MODEL, Reader, guarded, safe, sha, locked, freeze, valid, key, desk, protocol
from d2_ordered_read import BASE
import d2_voice_scope_cases as challenge

ROOT=BASE/"voice-scope-1"
CASES="1eec0048f32080dd7ea1ea0d6b790d07765723746fff7be5da74f9b8a57b1a40"


def samples(check):
    from catalog.services.academic_reading import Page, Volume, digest
    from catalog.services.academic_links import MentionIndex
    from catalog.services.retrieval import attribution_scope as scope,chapter_inquiry as iq,chapter_dialogue as cd
    forms=scope.Forms(MentionIndex({"entries":[]}))
    for case in sorted(challenge.cases(),key=key):
        text=case["text"]
        src=dict(work="control",edition="control",asset="3"*32,revision="control",rev="4"*32,pages=1)
        book=Volume(src,[Page(1,"test1","1",text,digest(text))],[])
        row=iq.focus.cr.Line(book.evidence([[1,0,len(text)]]),(0,),(),(),0)
        line=cd.Passage("control",0,row,"语境",(),None,None)
        window=iq.ClauseRange(book,[line],check)
        # Same marked words for both methods, including negated reports. Never provide the gold actor.
        question=case["question"]+"核对“"+case["thesis"]+"”是谁的表述。"
        probe=iq.Probe(key(text),key(["test",text,question]),question,(0,),(0,),(),0,0,"empty")
        yield case,forms,window,probe,window.request(probe,MODEL)


def trial(check,store,args):
    from catalog.services.retrieval import attribution_scope as scope
    ROOT.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(ROOT)
    valid(sha(Path(challenge.__file__))==CASES,"control_change")
    tests=list(samples(check))
    calls=[req[0] for _,_,_,_,req in tests]
    valid(len(set(calls))==len(tests)==16,"cases")
    plan=dict(inputs=calls,control=CASES,protocol=protocol(),code=sha(Path(__file__)),
              source=[sha(Path(m.__file__)) for m in (scope,scope.reports,scope.intro)],
              synthetic=True,criterion="literal_person_for_target_or_no_person")
    if not args.plan:
        valid(not args.batches and all(store.get(k) is None for k in calls),"already_answered")
        print("plan",freeze(ROOT/"trial.json",plan),flush=True)
        return
    valid(locked(ROOT/"trial.json",args.plan)==plan,"trial_changed")
    reader=Reader(check,store,args.batches)
    committed=[]
    try:
        for case,forms,w,q,req in tests:
            raw=reader.ask("voice-specimen",*req[:4],check,req[4])
            if raw is None:
                print("incomplete",len(committed),flush=True)
                return
            decision=w.bind(q,MODEL,raw)
            # Freeze all outputs before reading expected names. New method does not see a target span until scoring.
            turns=scope.turns(case["text"],forms)
            committed.append([req[0],key(raw),key(decision),key(turns)])
    finally:
        reader.finish()
    check()
    outputs=freeze(ROOT/"trial-answers.json",dict(plan=args.plan,locked=committed))
    result={"prior":Counter(),"source":Counter()}
    by_case=[]
    for row,(case,forms,w,q,req) in zip(committed,tests,strict=True):
        raw=store.get(row[0])
        text=case["text"]
        frames=scope.turns(text,forms)
        valid(key(raw)==row[1] and key(frames)==row[3] and text.count(case["thesis"])==1,"inputs")
        a=text.index(case["thesis"])
        b=a+len(case["thesis"])
        values={"source":scope.proposed_name(text,frames,a,b),"prior":raw["reply"]["称谓"].strip()}
        target=case["expected"]
        good={}
        for name,pred in values.items():
            # "无" and role labels do not claim a personal name. Record a literal empty field separately.
            person=pred if pred and pred not in {"无","未明","作者","研究者","学者","受访者","未知","我","本文","作者本人"} else ""
            exact=bool(person==target)
            good[name]=exact
            result[name].update(cases=1,person_hit=int(bool(target and exact)),no_person=int(not target and exact),
                                exact=int(exact),blank=int(not target and not pred),
                                wrong_nonempty=int(bool(person) and not exact),
                                literal=int(pred==target))
        by_case.append([case["n"],good])
    for name,total in result.items():
        total["pairs"]=sum(all(g[name] for n,g in by_case if n%8==i) for i in range(8))
    receipt=dict(control=CASES,plan=args.plan,outputs=outputs,counts=result,grades=by_case,synthetic=True)
    print("answers",outputs,"score",freeze(ROOT/"trial-score.json",receipt),result,flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("plan",nargs="?")
    parser.add_argument("--batches",type=int,choices=range(5),default=0)
    args=parser.parse_args()
    safe(lambda:guarded("scope-trial",lambda check,store:trial(check,store,args)))
