"""Paired reading of one original sentence, first in the saved batch and then as sole citable text.

No blind queries, model interpretations, scope cues or expected answers in the request.
An audit of wording and selection, never verification of a claim or a new library draft.
"""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from books import knowledge, shelf_session, shelf_step
from contexts import session
from d2_discourse_plan import BASE, MODEL, desk, key, sha, valid
from d2_ordered_units import Reader
from d2_scholar_trial import limited

VERSION = "one-sentence-scope-1"
LIMIT = 8


def base_request(book, record):
    from catalog.services.research import scope_evidence as se
    from catalog.services.retrieval import ordered_compilation as oc
    _, parents, _ = se.marks.prepare(book, record)
    rows = [SimpleNamespace(proof=p, stream=0) for p in record["context"]]
    start = record["context"].index(parents[0])
    model = record["source"]["model"]
    request = oc.request(book, rows, start, start+len(parents), model)
    valid(request[0] == record["source"]["input"] and len(parents)>1, "changed_batch")
    _, parts = oc.clauses.sections(book, rows[start:start+len(parents)])
    return request, parents, parts


def split(book, original, model, index):
    """Keep prompt, source characters, source order, original codes and budget. Narrow the evidence."""
    from catalog.services.retrieval import ordered_compilation as oc
    handle, prompt, data, schema, limit = original
    rows = data["原文"]
    chosen = [r for r in rows if int(r[1]) == index]
    valid(chosen and len(chosen)<len(rows), "single_target")
    body = dict(data, 前文=data["前文"]+"".join(t for _,i,t in rows if int(i)<index),
                原文=chosen, 后文="".join(t for _,i,t in rows if int(i)>index)+data["后文"])
    def flat(d):
        return d["前文"]+"".join(t for _,_,t in d["原文"])+d["后文"]
    valid(flat(data)==flat(body), "lost_context")
    narrowed = deepcopy(schema)
    for field in oc.FUNCTIONS:
        narrowed["properties"]["判断"]["items"]["properties"][field]["items"]["enum"] = [c[0] for c in chosen]
    return oc.cr.rv.call(book, model, [VERSION,handle,index], prompt, body, narrowed, limit)


def inspect(request, model, answer, parts, anchor, span):
    """Accept the same draft constraints in both arms. Never count a nearby mention as direct use."""
    from catalog.services.retrieval import ordered_compilation as oc
    from catalog.services.research import scope_evidence as se
    raw = oc.cr.rv.reply(request, model, answer)
    valid(type(raw) is dict and raw.keys()=={"判断","待查"} and type(raw["判断"]) is list
          and oc._text(raw["待查"],80), "invalid_reply")
    spec = request[3]["properties"]["判断"]["items"]["properties"]
    subset = {code:parts[code] for code,_,_ in request[2]["原文"]}
    rows, rejected, seen = [], [], set()
    start, stop = span
    offset = 0
    cuts = {}
    for code,_,text in request[2]["原文"]:
        if subset[code][2]["id"]==anchor:
            cuts[code] = (offset, offset+len(text))
            offset += len(text)
    valid(0<=start<stop<=offset, "invalid_cue")
    sentence = "".join(t for code,_,t in request[2]["原文"] if code in cuts)
    cue = sentence[start:stop]
    for i,item in enumerate(raw["判断"]):
        stamp = key(item)
        try:
            valid(stamp not in seen, "repeated")
            seen.add(stamp)
            # Only validate and inspect role assignments. No resulting unit enters a notebook.
            oc._unit(None,item,spec,subset,{},[],{},i,{})
        except ValueError as exc:
            if str(exc) not in {"fields","codes","category","text","same_clause","missing_basis","repeated"}:
                raise
            rejected.append([i,str(exc)])
            continue
        pieces = [(*cuts[code],role) for k,role in oc.FUNCTIONS.items() for code in item[k] if code in cuts]
        if not pieces:
            continue
        where,roles = se.coverage(start,stop,pieces)
        rows.append(dict(position=i, basis=any(p[-1]=="supports" for p in pieces),
                         selected=where=="selected", specified=bool(item["范围"].strip()),
                         scope=cue in item["范围"], statement=cue in item["释义"],
                         qualifier=where=="selected" and "qualifies" in roles,
                         at_limit=len(item["范围"])==55, use=where, roles=roles))
    flags = {k:any(r[k] for r in rows) for k in
             ("basis","selected","specified","scope","statement","qualifier","at_limit")}
    flags.update(used=bool(rows), preserved=any(r["selected"] and (r["scope"] or r["statement"]
                 or r["qualifier"]) for r in rows), rejected=bool(rejected))
    return dict(receipt=key(answer),rows=rows,rejected=rejected, flags=flags)


def choose(population, limit=LIMIT):
    """Spread distinct batch inputs over editions using only source identities, never model wording."""
    seen, by_edition = set(), defaultdict(list)
    for row in sorted(population,key=lambda x:key([VERSION,x["anchor"],x["input"],x["span"]])):
        if row["input"] in seen:
            continue
        seen.add(row["input"])
        by_edition[row["ordinal"]].append(row)
    order = sorted(by_edition,key=lambda n:key([VERSION,n]))
    return [by_edition[n][i] for i in range(max(map(len,by_edition.values()),default=0))
            for n in order if i<len(by_edition[n])][:limit]


def inventory(watch, store, args):
    from catalog.services.research import reading_alternatives as alt, scope_evidence as se
    from catalog.services.research import scan_dependencies, scan_queue, compilation_receipts
    from catalog.services.retrieval import ordered_compilation as oc
    import book_review_desk as ui
    plan,items,access,receipt,current = shelf_step.prepare(watch,store,args)
    allowed = alt.usable(ui.artifact(plan["knowledge"]),desk.last(BASE/scan_dependencies.STATUS),
                         ui.artifact(plan["layout"]),scan_dependencies.VERSION,scan_queue.INDEX)
    candidates, requests, counts = [], {}, Counter()
    for ordinal,item in enumerate(items,1):
        current()
        part = ui.artifact(receipt["books"][item["edition"]])
        if not part["summary"]["counts"]["drafts"]:
            continue
        book,records,_,_ = knowledge.reopen(item, access, part, watch)
        fetch = compilation_receipts.bound(ui.artifact,ui.artifact(part["entry"]["ledger"]),part["entry"])
        for record in records:
            watch()
            members = {e["unit"]["id"] for e in record["entries"]}
            if not members or not members<=allowed or len(record["coverage"])<2 or record["holds"]:
                continue
            src = record["source"]
            valid(src["model"]==MODEL, "different_model")
            request, parents, parts = base_request(book,record)
            counts.update(batches=1)
            for pos,parent in enumerate(parents,1):
                text = "".join(book.verify(parent))
                hints = list(se.wording(text))
                counts.update(sentences=1)
                if len(hints)!=1 or hints[0][-1]:
                    continue
                kind,a,b,_ = hints[0]
                if (b-a<4 or text.count(text[a:b])!=1 or
                        any(ch in text for ch in '“”「」『』"') or record["coverage"][pos-1]["label"]=="原文异常"):
                    continue
                focus = split(book,request,MODEL,pos)
                original = fetch(src["input"],src["response"])
                old = inspect(request,MODEL,original,parts,parent["id"],[a,b])
                valid(old["receipt"]==src["response"] and not old["rejected"], "invalid_baseline")
                row = dict(ordinal=ordinal, snapshot=book.snapshot, input=request[0], span=[a,b],
                           index=pos, size=len(parents), kind=kind, anchor=parent["id"],
                           focused=focus[0], response=src["response"], record=record["id"])
                candidates.append(row)
                requests[key(row)] = (focus,parts,old)
        del book,records
    current()
    selection = choose(candidates)
    valid(selection and len({x["focused"] for x in selection})==len(selection), "empty_selection")
    result = dict(after=args.after,knowledge=plan["knowledge"],layout=plan["layout"],cases=selection,
                  version=VERSION,model=MODEL,population=key(candidates),counts=dict(counts,
                  eligible=len(candidates),editions=len(set(x["ordinal"] for x in candidates))),
                  code=[sha(Path(m)) for m in (__file__,oc.__file__,oc.clauses.__file__,se.__file__,
                                              se.ar.__file__,se.marks.__file__,oc.cr.rv.__file__)],
                  publication=False,academic_acceptance=None)
    return current,result,[requests[key(row)] for row in selection]


def compare(pairs):
    changes = defaultdict(Counter)
    for pair in pairs:
        if pair["single"] is None:
            continue
        for flag,v in pair["batch"]["flags"].items():
            w = pair["single"]["flags"][flag]
            changes[flag]["both" if v and w else "batch_only" if v else "single_only" if w else "neither"]+=1
    return {field:dict(result) for field,result in changes.items()}


def run(check, store, args):
    from books.argument_length import room_for_model
    from d2_voice_cycle import resident
    from pressure_guard import mac_level
    from resource_cycle import inactive
    watch,budget = limited(store,check)
    print("budget",budget.key,flush=True)
    current,plan,requests = inventory(watch,store,args)
    stamp = key(plan)
    if not args.plan:
        valid(not args.batch,"freeze_first")
        store.put(stamp,plan)
        valid(plan==store.get(stamp),"lost_plan")
        print("plan",stamp,plan["counts"],[(r["ordinal"],r["kind"],r["size"],r["index"])
              for r in plan["cases"]],flush=True)
        return
    valid(stamp==args.plan and store.get(stamp)==plan,"stale_plan")
    if args.batch:
        shelf_session.require_ready(store,stamp)
        budget.measure(0,"before_lease")
        if (mac_level()!=1 or not inactive() or resident(watch) or mac_level()!=1
                or not room_for_model(budget.previous)):
            raise InterruptedError("not_idle")
    reader = Reader(watch,store,int(args.batch))
    local = reader.chapter_budget = shelf_session.BatchBudget(budget,mac_level)
    pairs = []
    try:
        for case,(req,parts,batch) in zip(plan["cases"],requests,strict=True):
            current()
            handle = req[0]
            marker = key([VERSION,"truncation",handle])
            truncated = store.get(marker)
            answer = store.get(handle)
            if truncated is not None:
                valid(truncated==dict(handle=handle,issue="incomplete") and answer is None, "invalid_stop")
            elif answer is None:
                if reader.calls>=reader.maximum:
                    print("pending",len(pairs),reader.calls,flush=True)
                    return
                shelf_session.require_ready(store,stamp)
                local.before_request(reader.calls)
                try:
                    answer = reader.ask("scope-pair",*req[:4],current,req[4])
                    valid(answer is not None and store.get(handle)==answer,"lost_answer")
                except ValueError as exc:
                    if str(exc)!="incomplete generation":
                        raise
                    current()
                    truncated = dict(handle=handle,issue="incomplete")
                    store.put(marker,truncated)
                    valid(store.get(marker)==truncated and store.get(handle) is None,"lost_truncation")
                local.after_receipt(reader.calls)
            single = None if truncated else inspect(req,MODEL,answer,parts,case["anchor"],case["span"])
            pairs.append(dict(anchor=case["anchor"],batch=batch,single=single,truncated=bool(truncated)))
    finally:
        reader.finish()
    current()
    result = dict(plan=stamp,pairs=pairs,paired=compare(pairs),publication=False,academic_acceptance=None)
    store.put(key(result),result)
    valid(result==store.get(key(result)) and len(pairs)==len(plan["cases"]), "incomplete_run")
    print("compared",key(result),"pairs",len(pairs),"incomplete",sum(p["truncated"] for p in pairs),
          "new_calls",reader.calls,result["paired"],flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    cli.add_argument("--plan")
    cli.add_argument("--batch",action="store_true")
    cli.set_defaults(resume=None)
    args = cli.parse_args()
    session.safe(lambda:session.protected("scope-pairs",args.batch,lambda check,store:run(check,store,args)))
