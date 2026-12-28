"""Run one volume in bounded batches. Archive.step guards each candidate before committing."""
from collections import Counter
import json
import time

from catalog.services.academic_reading import ensure, digest
from catalog.services.academic_units import PROMPT, VERSION, bind, packet, schema
from pressure_guard import mac_level
from theory_local import Local


def start_model(check, store, base):
    levels=[]
    for _ in range(5):
        check()
        level=mac_level()
        if level not in (1,2):
            raise InterruptedError("pressure")
        levels.append(level)
        time.sleep(1)
    if levels.count(1)<2:
        store.event("generation",VERSION,"deferred",levels=levels)
        raise InterruptedError("idle_required")

    usage=Counter()
    def record(stats):
        usage["calls"]+=1
        usage["tokens"]+=(stats.get("prompt") or 0)+(stats.get("generated") or 0)
        usage["ms"]+=stats["ms"]
        with (base/"model.jsonl").open("a") as f:
            print(json.dumps(dict(at=time.time(),**stats)),file=f)
    model=Local(check,record)
    model.usage=usage
    return model


def read_batch(book, plan, model, store, scope, *, limit, group=None):
    """Single volume. On every resume reverify prior citations, including context-only windows."""
    counts, done = Counter(), {}
    for i,part in enumerate(plan["parts"]):
        if group is not None and part["group"]!=group:
            continue
        x,proofs=packet(book,plan,i)
        shape=schema(len(proofs))
        key=digest([VERSION,model.digest,book.snapshot,part,PROMPT,shape,x])
        def compile_one():
            if not proofs:
                return dict(status="无成果",units=[],review="仅空白")
            scope()
            return model.generate(PROMPT,x,shape,900)
        raw=store.get(key)
        if raw is None:
            if counts["invoked"]>=limit:
                break
            if proofs:
                counts["invoked"]+=1
            else:
                counts["whitespace"]+=1
            def validated():
                value=compile_one()
                bind(book,part,value,proofs,model.digest,key)
                return value
            raw=store.step("interpret",key,validated,scope)
        else:
            counts["reused"]+=1
        candidate=bind(book,part,raw,proofs,model.digest,key)
        dest=digest(["bound",key,VERSION])
        store.put(dest,candidate)
        done[str(i)]=dest
        counts["processed"]+=1
        counts["units"]+=len(candidate["units"])
        counts["holds"]+=candidate["status"] in ("待补读","原文异常")
        counts["flagged"]+=sum(bool(u["review_flags"]) for u in candidate["units"])
    scope()
    receipt=dict(snapshot=book.snapshot,protocol=VERSION,model=model.digest,
                 plan=digest(plan),group=group,processed=done,total=len(plan["parts"]))
    store.put(digest(receipt),receipt)
    return dict(counts, pending=len(plan["parts"])-len(done), receipt=digest(receipt))


def current_readings(book,plan,model_id,store,scope):
    """Only replay material that can be re-bound to a fresh authoritative volume."""
    readings,units={},{}
    scope()
    for i,part in enumerate(plan["parts"]):
        if i%100==0:
            scope()
        data,proofs=packet(book,plan,i)
        key=digest([VERSION,model_id,book.snapshot,part,PROMPT,schema(len(proofs)),data])
        raw=store.get(key)
        if raw is None:
            continue
        reading=bind(book,part,raw,proofs,model_id,key)
        readings[i]=reading
        for unit in reading["units"]:
            units[unit["id"]]=dict(unit,group=part["group"],edition=book.source["edition"])
    scope()
    return readings,units


def synthesize_batch(book, plan, model, store, scope, *, limit):
    from catalog.services.academic_synthesis import (PROTOCOL, PROMPT as REVISIT, proposals,
        prepare_pair, bind_pair, argument_dossier)
    from catalog.services.academic_wiki import chapter_view
    from catalog.services.academic_reading import leaf_states
    readings,units=current_readings(book,plan,model.digest,store,scope)
    relations,waiting=[],[]
    ensure(readings,"nothing_read")
    invoked=pending=0
    for pos,(a,b) in enumerate(proposals(units.values())):
        if pos%64==0:
            scope()
        left,right=units[a],units[b]
        data,shape=prepare_pair(left,right,{book.source["edition"]:book})
        key=digest([PROTOCOL,model.digest,a,b,data,REVISIT,shape])
        def infer():
            scope()
            return bind_pair(left,right,model.generate(REVISIT,data,shape,440),model.digest,key)
        result=store.get(key)
        if result is None:
            if invoked>=limit:
                pending+=1
                continue
            result=store.step("revisit",key,infer,scope)
            invoked+=1
        ensure(result["input"]==key,"wrong_revisit")
        if result["status"]=="candidate":
            relations.append(result["relation"])
        else:
            waiting.append(result)
    view=chapter_view(book,plan,readings,relations)
    dossier=argument_dossier(view)
    from catalog.services.academic_notebook import Notebook
    notes=Notebook(view["nodes"].values(),{book.source["edition"]:book})
    leaves=store.get(digest(["leaves-1",digest(plan)]))
    states=Counter(state for _,state in leaf_states(leaves,plan,readings)) if leaves else None
    scope()
    from catalog.services.academic_outline import outline
    from catalog.services.academic_links import ResearchLinks
    navigation=None
    if not pending and invoked<limit:
        navigation=outline(view,model,store,scope,limit=limit-invoked)
    rows=[*notes.graph.nodes.values(),*(navigation["records"] if navigation else ())]
    deps=ResearchLinks(rows,notes.proofs)
    ensure(len(deps.nodes)==len(rows),"orphan_summary")
    dependencies={k:dict(kind=v["kind"],refs=v["refs"],parents=v["parents"]) for k,v in deps.nodes.items()}
    report=dict(dossier=dossier,dependencies=dependencies,outline=navigation,unresolved=waiting,unread_pairs=pending,
                leaf_states=dict(states) if states else None,protocol=PROTOCOL)
    if navigation is not None:
        navigation.pop("invoked")
    scope()
    store.put(digest(report),report)
    return dict(processed=len(readings),pending=len(plan["parts"])-len(readings),units=len(units),
                relations=len(relations),outlines=len(navigation["summaries"]) if navigation else 0,
                volume=bool(navigation and navigation["volume"]),holds=len(waiting),pair_backlog=pending,
                outline_groups_pending=len(navigation["unresolved"]) if navigation else len(view["chapters"]),
                receipt=digest(report))


def stage_book(book,plan,guard):
    """Dry-run the actual packetizer. A ready packet is still unread."""
    rows=[]
    for i,part in enumerate(plan["parts"]):
        if i%32==0:
            guard()
        data,proofs=packet(book,plan,i)
        size=0
        for sid,n,line in data["focus"]:
            ref=proofs[sid]
            segment,=ref["segments"]
            ensure(segment["page_number"]==n and book.verify(ref)==[line],"bad_input_address")
            size+=len("".join(line.split()))
        rows.append(dict(packet=digest([data,proofs]),sentences=len(proofs),characters=size,
                         proof=part["proof"],state="pending"))
    ensure(sum(r["characters"] for r in rows)==plan["characters"],"input_coverage")
    return dict(snapshot=book.snapshot,plan=digest(plan),protocol=VERSION,
                prompt=digest(PROMPT),queue=rows)
