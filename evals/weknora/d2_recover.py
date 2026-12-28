"""Retry a failed local window without overwriting, truncating or blessing the original.

Keep child outputs and their exact input identities separate from the sealed retrieval study.
A successful subdivision can supply private editorial previews, not the original D2 arm.
"""
import argparse
from collections import Counter
import json
import os
import re
from pathlib import Path
import traceback

from d2_work import BASE, desk, shelf, volume, TrialGuard

METHOD="sentence-recovery-4"
WIDTH=240
SUFFIX="""
本次按句组补读。focus 每行为 [句号编号, 页, [[片段号, 原文], …]]。
evidence 每条选片段号 part，系统引用它所在的整句。role 表示证据的作用，同一句用同一作用。
field 选所指片段明确的限定、方法或材料等，未细分则填整句。不能抄写或改写原文。
前后片段仅供理解。每次至多两个判断，能少则少，目录、页首标题和纯过渡不生成命题。
如有未容纳的命题、证据或范围，more 填 true，说明缺口。不要把上下文写成新判断。"""


def numbered(child):
    """Let the model point to existing characters, including internal line breaks."""
    from catalog.services.academic_reading import ensure
    rows=[]
    parts={}
    for i,page,text in child["focus"]:
        fragments=[]
        for clause in re.split(r"(?<=[，。；！？：、,;!?])",text):
            # Do not create a selectable whitespace-only label.
            for start in range(0,len(clause),60):
                s=clause[start:start+60]
                if not s.strip():
                    if s:
                        fragments.append([0,s])
                    continue
                k=len(parts)+1
                parts[k]=(i,s)
                fragments.append([k,s])
        ensure("".join(s for _,s in fragments)==text,"fragment_coverage")
        rows.append([i,page,fragments])
    ensure(parts,"empty_sentence")
    return dict(child,focus=rows),parts


def resolve(raw,parts):
    """A fragment and its supporting sentence are chosen in one operation."""
    from catalog.services.academic_reading import ensure
    from catalog.services.academic_units import ROLES,FACETS
    units=[]
    for unit in raw["units"]:
        ensure("facets" not in unit,"wrong_part")
        facets=[]
        roles={}
        for f in unit["evidence"]:
            ensure(type(f) is dict and set(f)=={"part","field","role"} and type(f["part"]) is int
                   and f["part"] in parts and f["role"] in ROLES and f["field"] in ("整句",*FACETS),
                   "wrong_part")
            i,quote=parts[f["part"]]
            ensure(roles.setdefault(i,f["role"])==f["role"],"conflicting_roles")
            if f["field"]!="整句":
                facets.append(dict(i=i,field=f["field"],quote=quote))
        units.append(dict(unit,facets=facets,evidence=[dict(i=i,role=r) for i,r in roles.items()]))
    return dict(raw,units=units)


def bounded(part_count):
    from catalog.services.academic_units import schema
    shape=schema(part_count)
    fields=shape["properties"]
    fields["units"]["maxItems"]=2
    unit=fields["units"]["items"]
    unit["required"].remove("facets")
    unit=unit["properties"]
    slot=unit.pop("facets")["items"]
    slot["properties"]["field"]["enum"].insert(0,"整句")
    unit["evidence"]["maxItems"]=4
    item=unit["evidence"]["items"]
    item["properties"]={"part":{"type":"integer","enum":list(range(1,part_count+1))},
                        "role":item["properties"]["role"],"field":slot["properties"]["field"]}
    item["required"]=["part","role","field"]
    for name,n in dict(speaker=24,question=48,statement=80,scope=50).items():
        unit[name]["maxLength"]=n
    fields["more"]={"type":"boolean"}
    shape["required"].append("more")
    return shape


def normalized(raw):
    """A capacity event never certifies that the material has been exhausted."""
    from catalog.services.academic_reading import ensure
    ensure(type(raw) is dict and type(raw.get("more")) is bool and type(raw.get("units")) is list,
           "missing_continuation")
    valid={k:v for k,v in raw.items() if k!="more"}
    ensure(len(raw["units"])<=2 and all(len(u["evidence"])<=4 for u in raw["units"]),"response_overflow")
    full=len(raw["units"])>=2 or any(len(u["evidence"])>=4
                                     for u in raw["units"])
    if raw["more"] or full:
        valid.update(status="待补读",review=("需再核本组剩余命题和限制。"+str(raw.get("review","")))[:100])
    return valid


def divide(data):
    """Partition existing sentence IDs once. Shorter inputs never change the stored offsets."""
    from catalog.services.academic_reading import ensure
    lines=data["focus"]
    ensure([x[0] for x in lines]==list(range(1,len(lines)+1)),"sentence_order")
    first=0
    while first<len(lines):
        last=first+1
        size=len(lines[first][2])
        while last<len(lines) and size+len(lines[last][2])<=WIDTH:
            size+=len(lines[last][2])
            last+=1
        left=data["before"]+"".join(x[2] for x in lines[:first])
        right="".join(x[2] for x in lines[last:])+data["after"]
        child=dict(before=left[-80:],focus=[[i+1,n,t] for i,(_,n,t) in enumerate(lines[first:last])],
                   after=right[:80])
        yield [x[0] for x in lines[first:last]],child
        first=last


def recover(book,plan,index,model_id,store,scope,*,generate=None,limit=0,deferred=frozenset(),
            before_retry=None):
    from catalog.services.academic_reading import ensure,digest
    from catalog.services.academic_units import VERSION,PROMPT,packet,schema,bind
    instruction=(PROMPT.replace("证据用 focus 的句号编号。","")
                 .replace("facets 只摘录已选证据句明说的条件、提出者、研究操作和比较材料。i 是句号编号，quote 是逐字连续片段。","")+SUFFIX)
    ensure(type(index) is int and 0<=index<len(plan["parts"]),"outside_volume")
    scope()
    part=plan["parts"][index]
    data,proofs=packet(book,plan,index)
    parent=digest([VERSION,model_id,book.snapshot,part,PROMPT,schema(len(proofs)),data])
    ensure(store.get(parent) is None,"already_completed")
    pieces=list(divide(data))
    ensure(pieces and [n for ids,_ in pieces for n in ids]==list(proofs),"coverage")
    lineage=digest([METHOD,WIDTH,parent,instruction])
    records=[]
    calls=0
    for ids,child in pieces:
        scope()
        local={i+1:proofs[sid] for i,sid in enumerate(ids)}
        ensure(all(book.verify(local[i])==[t] for i,_,t in child["focus"]),"source_changed")
        request,parts=numbered(child)
        shape=bounded(len(parts))
        key=digest([lineage,request,ids,shape])
        # Only an explicitly failed group may take the incomplete fallback.
        # Never trust the rejected term or speaker, or overwrite a validated group.
        original=key
        prompt=instruction
        if key in deferred and store.get(key) is None:
            prompt+="\n本次仅补读论述与证据。人名与术语另核，speaker 和 term 必须留空。"
            fields=shape["properties"]["units"]["items"]["properties"]
            for name in ("speaker","term"):
                fields[name]={"type":"string","enum":[""]}
            key=digest(["defer-literals-1",original,prompt,shape])
        def validate(raw):
            resolved=resolve(normalized(raw),parts)
            if original!=key:
                ensure(all(u["term"]==u["speaker"]=="" for u in resolved["units"]),"untrusted_literal")
                if resolved["status"]!="原文异常":
                    resolved.update(status="待补读",review=("人名与术语仍需另核。"+resolved["review"])[:100])
            return bind(book,part,resolved,local,model_id,key)
        def step():
            raw=generate(prompt,request,shape,900)
            validate(raw)
            return raw
        raw=store.get(key)
        if raw is None:
            if calls>=limit or generate is None:
                continue
            if original!=key and before_retry:
                before_retry(original,key)
            raw=store.step("sentence-recovery",key,step,scope)
            calls+=1
        reading=validate(raw)
        records.append(dict(ids=ids,key=key,reading=reading,failed_source=original if key!=original else None))
    scope()
    covered=[i for r in records for i in r["ids"]]
    complete=len(records)==len(pieces)
    ensure(not complete or covered==list(proofs),"incomplete")
    status=Counter(r["reading"]["status"] for r in records)
    report=dict(method=METHOD,parent=parent,model=model_id,plan=digest(plan),index=index,proof=part["proof"],
        lineage=lineage,parts=len(pieces),pending=len(pieces)-len(records),covered=len(covered),
        total=len(proofs),states=dict(status),children=records,
        review_boundaries=True,official=False,original_experiment_eligible=False)
    return report,calls


def previews(report,book,actor,check):
    from catalog import models as m
    from catalog.services.academic_units import VERSION
    from catalog.services.academic_reading import ensure,digest
    from catalog.services.academic_review import active,preview
    from catalog.services.academic_notebook import Notebook
    ensure(report["pending"]==0 and report["covered"]==report["total"],"unread_children")
    revision=m.DocumentRevision.objects.select_related("asset__edition").get(pk=book.source["rev"])
    active(revision,actor,book.source["revision"])
    rows=[]
    proposals=[]
    holds=[]
    for piece in report["children"]:
        check()
        result=piece["reading"]
        if result["status"] in ("待补读","原文异常"):
            for unit in result["units"]:
                ensure("incomplete_reading" in unit["review_flags"],"unmarked_hold")
                rows.append(dict(unit,edition=book.source["edition"]))
                holds.append(unit["id"])
        if result["status"]!="有成果":
            continue
        for u in result["units"]:
            # The neighboring context is not independent evidence. Cross-group synthesis stays on hold.
            candidate={**u,"review_flags":sorted(set(u["review_flags"])|{"check_split_context"})}
            req,pair=preview(book,revision,actor,candidate,model=report["model"],
                             protocol=VERSION+"+"+METHOD,input_key=piece["key"])
            proposals.append(dict(id=u["id"],change=str(req),pair=digest(pair)))
            rows.append(dict(candidate,edition=book.source["edition"]))
    notes=Notebook(rows,{book.source["edition"]:book})
    ensure(len(notes.notes)==len(proposals)+len(holds) and all(n["kind"]!="reading_lead"
           for n in notes.graph.nodes.values()),"review_required")
    active(revision,actor,book.source["revision"])
    return dict(proposals=proposals,held_notes=holds,dependencies=notes.dependency_map(),submitted=0)


def audit_links(report,book,actor,check):
    """Exercise backlinks and address invalidation without persisting an export."""
    from catalog.services.academic_notebook import Notebook
    from catalog.services.academic_reading import ensure,digest
    from catalog.services.academic_wiki import page_link
    from reading.academic_reference import research_reference
    ed=book.source["edition"]
    units=[dict(u,edition=ed) for c in report["children"] for u in c["reading"]["units"]
           if "incomplete_reading" in u["review_flags"]]
    ensure([u["id"] for u in units]==report["preview"]["held_notes"] and units,"empty_selection")
    def build(withdrawn=()):
        return Notebook(units,{ed:book},withdrawn=withdrawn)
    context=build()
    links=revoked=0
    rows=[]
    for source,proof in sorted(context.proofs.items()):
        check()
        resolved=research_reference(actor,book,proof)
        ensure(resolved["proof"]==source and resolved["source_status"]=="available","changed_address")
        affected=context.graph.affected([source])
        wanted={x["id"] for x in context.graph.backlinks(source)}
        ensure(wanted and wanted<=affected,"missing_backlinks")
        local={key for key,dist in context.local(source,depth=1,limit=100) if dist==1}
        ensure(local==wanted,"lost_local_edges")
        hidden=build([source])
        ensure(context.graph.nodes.keys()-affected==hidden.graph.nodes.keys() and
               source not in hidden.proofs and not hidden.graph.backlinks(source),"stale_link")
        for key,value in hidden.graph.nodes.items():
            ensure(context.graph.nodes[key]==value,"collateral_change")
        revoked+=len(affected)
        links+=len(wanted)
        rows.append(dict(source=source,affected=sorted(affected)))
    def render(nb):
        text=nb.markdown(list(nb.notes))
        for uid,note in nb.notes.items():
            ensure(text.count(" ^"+note)==1,"missing_markdown_block")
            for key in nb.graph.nodes[uid]["refs"]:
                ensure("]("+page_link(nb.proofs[key])+")" in text,"missing_page")
        return digest(text)
    check()
    before=render(context)
    restored=build()
    ensure(render(restored)==before and restored.dependency_map()==context.dependency_map(),"restore_drift")
    return dict(source=digest(report),links=links,notes=len(units),proofs=len(rows),withdrawals=len(rows),
                affected_visits=revoked,impact=digest(rows),markdown=before,exported=0,restored=True)


def run(edition,index,limit,check,*,defer_literals=False,revisit=None,check_links=False):
    items,access,scope=shelf(check)
    from catalog.services.academic_reading import ensure,digest
    from django.contrib.auth import get_user_model
    from django.db import connection
    from theory_jobs import Archive
    from deep_jobs import start_model
    from theory_local import Local
    actor=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        ensure(cursor.fetchone()[0]=="on","readonly")
    with Archive(BASE/"artifacts") as store:
        book,plan=volume(items[edition-1],access,store,check,scope)
        deferred=set()
        with store.log.open() as stream:
            for entry in map(json.loads,stream):
                if entry["job"]=="sentence-recovery" and (
                    entry["status"]=="failed" and defer_literals or entry["status"]=="defer_literals"):
                    deferred.add(entry["key"])
        local=Local(check,lambda _:None)
        try:
            initial,_=recover(book,plan,index,local.digest,store,scope,deferred=deferred)
        finally:
            local.http.close()
        with store.log.open() as stream:
            ensure(any(r["job"]=="interpret" and r["key"]==initial["parent"] and r["status"]=="failed"
                   for r in map(json.loads,stream)),"no_failed_window")
        report,calls=initial,0
        if limit and initial["pending"]:
            model=start_model(check,store,BASE)
            try:
                ensure(model.digest==initial["model"],"different_model")
                def remember(original,retry):
                    scope()
                    store.event("sentence-recovery",original,"defer_literals",retry=retry)
                report,calls=recover(book,plan,index,model.digest,store,scope,generate=model.generate,
                                     limit=limit,deferred=deferred,before_retry=remember)
            finally:
                model.http.close()
        if not report["pending"]:
            report["preview"]=previews(report,book,actor,check)
        scope()
        receipt=digest(report)
        store.put(receipt,report)
        result=dict(edition=edition,index=index,receipt=receipt,calls=calls,processed=len(report["children"]),
                    pending=report["pending"],sentences=report["covered"],total=report["total"],
                    holds=len(report.get("preview",{}).get("held_notes",[])),
                    states=report["states"],pairs=len(report.get("preview",{}).get("proposals",[])),
                    submitted=0,context_review=True)
        if check_links:
            ensure("preview" in report,"unread_children")
            stats=audit_links(report,book,actor,check)
            scope()
            store.put(digest(stats),stats)
            result["links"]=dict(stats,receipt=digest(stats))
        if revisit is not None:
            from d2_revisit import review
            ensure(limit==0 and 0<=revisit<=4 and "preview" in report,"incomplete_context")
            extra=review(book,plan,report,store,scope)
            if revisit and extra["pending"]:
                model=start_model(check,store,BASE)
                try:
                    ensure(model.digest==report["model"],"different_model")
                    extra=review(book,plan,report,store,scope,generate=model.generate,limit=revisit)
                finally:
                    model.http.close()
            result["revisit"]=extra
            result["calls"]+=extra["calls"]
        scope()
        return result


if __name__=="__main__":
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument("--edition",required=True,type=int,choices=range(1,59),metavar="1..58")
    parser.add_argument("--index",required=True,type=int)
    parser.add_argument("--limit",default=0,type=int,choices=range(5))
    parser.add_argument("--defer-literals",action="store_true",help="retry failed groups with names and terms held out")
    parser.add_argument("--revisit",type=int,choices=range(5),help="check held items against the unsplit passage")
    parser.add_argument("--check-links",action="store_true",help="rebind private notes and simulate withdrawals")
    args=parser.parse_args()
    if (args.revisit is not None or args.check_links) and (args.limit or args.defer_literals):
        parser.error("finish recovery before revisiting")
    desk.verify_directory(BASE)
    try:
        with TrialGuard(BASE,"d2-recovery") as guard:
            def check():
                guard.check()
                if desk.request(BASE)!="release":
                    raise InterruptedError("operator")
            row=run(args.edition,args.index,args.limit,check,defer_literals=args.defer_literals,
                    revisit=args.revisit,check_links=args.check_links)
        desk.record(BASE,"review","snapshot",row)
        print(json.dumps(row,ensure_ascii=False))
    except Exception as exc:
        state="deferred" if str(exc)=="idle_required" else "paused" if isinstance(exc,InterruptedError) else "failed"
        desk.record(BASE,"review",state,dict(edition=args.edition))
        known={"invalid_evidence","ungrounded_term","ungrounded_speaker","context_only","bad_unit",
               "unbound_facet","facet_text_changed","missing_hold_reason","inconsistent_status",
               "missing_continuation","incomplete generation","unbound_statement","idle_required",
               "wrong_part","response_overflow","conflicting_roles"}
        print(type(exc).__name__,str(exc) if str(exc) in known else state,
              [(Path(t.filename).name,t.lineno) for t in traceback.extract_tb(exc.__traceback__)[-6:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)
