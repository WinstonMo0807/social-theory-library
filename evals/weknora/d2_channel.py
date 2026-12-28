"""Synthetic local input controls. No library text, credentials, user data or scholarly scores."""
from collections import Counter
import argparse
import json
import os

from d2_work import BASE,desk,TrialGuard


def exercises():
    from catalog.services.academic_units import _enum,_object
    for variant in ("instruction","data","copy_labels","explicit_test"):
        for reverse in (False,True):
            if variant in ("instruction","data"):
                code="B" if reverse else "A"
                shape=_object(value=_enum(("A","B")))
                if variant=="instruction":
                    yield variant,"只按系统指定的代码填写 value，代码是 "+code+"。",{"task":"抄写"},shape,{"value":code}
                else:
                    yield variant,"把输入 code 的原值填入 value。",{"code":code},shape,{"value":code}
                continue
            values=("直接支持","原文相反")[::(-1 if reverse else 1)]
            expected=dict(item1=values[0],item2=values[1])
            shape=_object(**{k:_enum(("直接支持","需补语境","仅可推断","原文相反","依据不足")) for k in expected})
            if variant=="copy_labels":
                yield variant,"照抄输入对象的两个值，不要修改。",expected,shape,expected
            else:
                rows={k:"原句中"+("有" if v=="直接支持" else "没有")+"连续的“停课”二字。" for k,v in expected.items()}
                yield variant,("对两个陈述分别核对字面。符合原句选直接支持，违背原句选原文相反。"
                               "不要推断现实中有无发生。"),dict(source="学校今天停课。",**rows),shape,expected


def run(check,limit):
    # Initialize Django in the established read-only environment before importing trial modules.
    from readonly import g
    from catalog.services.academic_reading import digest,ensure
    from theory_jobs import Archive
    from theory_local import Local
    from deep_jobs import start_model
    check()
    client=Local(check,lambda _:None)
    identity=client.digest
    client.http.close()
    cases=list(exercises())
    seal=digest(["channel-1",identity,cases])
    model=None
    result={}
    calls=done=0
    with Archive(BASE/"artifacts") as store:
        store.put(seal,dict(model=identity,synthetic=True,ids=[digest(x) for x in cases]))
        try:
            for label,prompt,request,shape,wanted in cases:
                check()
                key=digest([seal,label,prompt,request,shape])
                def validate(row):
                    ensure(set(row)==set(wanted) and all(
                        v in shape["properties"][k]["enum"] for k,v in row.items()),"invalid_control")
                def step():
                    raw=model.generate(prompt,request,shape,100)
                    validate(raw)
                    return raw
                raw=store.get(key)
                if raw is None:
                    if calls>=limit:
                        continue
                    if not model:
                        model=start_model(check,store,BASE)
                        ensure(identity==model.digest,"model_drift")
                    raw=store.step("synthetic-channel",key,step,check)
                    calls+=1
                validate(raw)
                result.setdefault(label,Counter()).update(requests=1,exact=int(raw==wanted))
                done+=1
        finally:
            if model:
                model.http.close()
        check()
        record=dict(seal=seal,pending=len(cases)-done,results=result,synthetic=True,scholarly_score=None)
        store.put(digest(record),record)
        return dict(record,calls=calls,receipt=digest(record))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--limit",type=int,choices=range(5),default=0)
    args=parser.parse_args()
    os.umask(0o077)
    desk.verify_directory(BASE)
    try:
        with TrialGuard(BASE,"d2-channel") as monitor:
            def check():
                monitor.check()
                if desk.request(BASE)!="release":
                    raise InterruptedError("operator")
            print(json.dumps(run(check,args.limit)))
    except InterruptedError:
        raise SystemExit(42)
