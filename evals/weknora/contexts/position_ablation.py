"""One-factor position diagnostics. No shelf access, no tuning against retrieval questions."""
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path

from contexts.session import protected, safe
from d2_discourse_plan import key,sha,valid
from d2_ordered_units import BASE,MODEL,Reader,desk
from d2_scholar_trial import limited
import d2_ordered_controls as controls

PROTOCOL = "position-ablation-1"
STATUS = PROTOCOL + ".status.jsonl"
CONTROL = "bea74c71758679db70b66d761439dfa712269d250cdc6f4d28ec123368588472"
FIELDS = ("发言位置", "范围位置")


def variant(req,arm):
    uid,task,data,original,limit = req
    schema = deepcopy(original)
    fields = schema["properties"]
    valid(list(fields)==schema["required"] and tuple(list(fields)[-2:])==FIELDS,"field_order")
    if arm=="empty_last":
        for name in FIELDS:
            values = fields[name]["enum"]
            valid(values[0]=="无" and len(values)>1,"changed_empty")
            values.append(values.pop(0))
    elif arm=="fields_first":
        names = [*FIELDS,*list(fields)[:-2]]
        schema["properties"] = {name:fields[name] for name in names}
        schema["required"] = names
    else:
        raise ValueError("unknown_arm")
    # Sorted-key hashes alone do not pin serialization order.
    handle = key([PROTOCOL,uid,arm,json.dumps([task,data,schema,limit],ensure_ascii=False)])
    return handle,task,data,schema,limit


def jobs(rv):
    included = {row[0] for row in controls.ADDITIONAL}
    for case,second,invert,req,mapping,role,grade,voice in controls.challenge(rv,MODEL):
        if case not in included or invert:
            continue
        position = str(1+int(second))
        expect = dict(speaker=position if voice else "无",scope=position if case=="limited" else "无")
        yield case,second,mapping,expect,req,{"original":req,**{
            arm:variant(req,arm) for arm in ("empty_last","fields_first")}}


def count(rows):
    totals = {}
    for case,second,expected,answers in rows:
        old = answers["original"]
        for arm,entry in answers.items():
            counts = totals.setdefault(arm,Counter())
            counts["n"]+=1
            if entry is None:
                counts["missing"]+=1
                continue
            for field,wanted in expected.items():
                group = field+("_present" if wanted!="无" else "_absent")
                counts[group]+=1
                counts[group+"_ok"]+=int(entry[field]==wanted)
                counts[field+"_chosen"]+=int(entry[field]!="无")
            counts["both_ok"]+=int(all(entry[k]==v for k,v in expected.items()))
            for k in ("grade","roles","voice","stance"):
                counts[k+"_changed"]+=int(entry[k]!=old[k])
    return {k:dict(v) for k,v in totals.items()}


def available(watch):
    from resource_cycle import inactive
    from d2_voice_cycle import resident
    from pressure_guard import mac_level
    watch()
    if mac_level()!=1 or not inactive() or resident(watch) or mac_level()!=1:
        raise InterruptedError("not_idle")


def resolve(reader,budget,authorize,job,req):
    handle,prompt,body,shape,limit = req
    marker = dict(job=job,handle=handle,limit=limit,state="incomplete")
    fail = key(marker)
    authorize()
    old = reader.store.get(handle)
    cut = reader.store.get(fail)
    if cut is not None:
        valid(old is None and cut==marker,"ambiguous_result")
        return None,fail
    if old is None:
        if reader.calls>=reader.maximum:
            return None,None
        budget.before_request(reader.calls)
    try:
        answer = reader.ask(job,handle,prompt,body,shape,authorize,limit)
    except ValueError as exc:
        if str(exc)!="incomplete generation" or old is not None:
            raise
        authorize()
        valid(reader.store.get(handle) is None,"unexpected_answer")
        reader.store.put(fail,marker)
        budget.after_receipt(reader.calls)
        return None,fail
    if old is None:
        budget.after_receipt(reader.calls)
    valid(answer is not None and reader.store.get(handle)==answer,"lost_reply")
    return answer,key(answer)


def step(check,store,plan=None,after=None):
    from catalog.services.retrieval import ordered_review as rv
    watch,budget = limited(store,check)
    controls.verify(rv,watch,store,CONTROL)
    suite = list(jobs(rv))
    valid(len(suite)==12 and len({r[0] for *_,variants in suite for r in variants.values()})==36,
          "bad_design")
    code = {p.name:sha(p) for p in (Path(__file__),Path(rv.__file__),Path(controls.__file__))}
    stamp = key([PROTOCOL,MODEL,code,CONTROL,suite])
    initial = desk.last(BASE/STATUS)
    def authorize():
        watch()
        valid(desk.last(BASE/STATUS)==initial and desk.last(BASE/controls.LOG)["checkpoint"]==CONTROL,
              "moved")
    authorize()
    if initial:
        valid(initial["plan"]==stamp,"changed_plan")
    if plan:
        valid(initial and initial["checkpoint"]==after and plan==stamp,"stale_permission")
    def read(generate):
        if generate:
            available(watch)
        reader = Reader(watch,store,int(generate))
        reader.chapter_budget = budget
        details,bindings = [],{}
        try:
            for case,second,mapping,expected,source,variants in suite:
                outputs = {}
                for arm,req in variants.items():
                    if arm=="original":
                        raw = store.get(req[0])
                        valid(raw is not None,"missing_baseline")
                        digest = key(raw)
                    else:
                        raw,digest = resolve(reader,budget,authorize,PROTOCOL+"-"+arm,req)
                    bindings[req[0]] = dict(arm=arm,digest=digest,complete=raw is not None)
                    outputs[arm] = rv.decode(req,mapping,MODEL,raw) if raw else None
                details.append((case,second,expected,outputs))
        finally:
            reader.finish()
        authorize()
        valid(reader.calls<=4,"batch_overflow")
        counts = count(details)
        obj = dict(protocol=PROTOCOL,model=MODEL,plan=stamp,code=code,baseline=CONTROL,
                   bindings=bindings,counts=counts,academic_acceptance=None)
        return obj, sum(x["digest"] is None for x in bindings.values())
    obj,pending = read(False)
    if initial:
        old = store.get(initial["checkpoint"])
        valid(old and key(old)==initial["checkpoint"] and old["plan"]==stamp and
              all(obj["bindings"][k]==v for k,v in old["bindings"].items() if v["digest"]),"lost_binding")
    else:
        valid(pending==24,"preexisting_answer")
    if plan and pending and key(obj)==after:
        before = pending
        obj,pending = read(True)
        valid(pending<before,"no_saved_result")
    stamp2 = key(obj)
    store.put(stamp2,obj)
    authorize()
    if not initial or initial["checkpoint"]!=stamp2:
        desk.append(BASE,STATUS,dict(plan=stamp,checkpoint=stamp2,pending=pending))
    print("plan",stamp,"checkpoint",stamp2,"pending",pending,flush=True)
    if not pending:
        print(obj["counts"])


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("--plan")
    parser.add_argument("--after")
    args = parser.parse_args()
    if bool(args.plan)!=bool(args.after):
        parser.error("Give both plan and checkpoint for one batch.")
    safe(lambda:protected(PROTOCOL,bool(args.plan),lambda check,store:step(check,store,args.plan,args.after)))
