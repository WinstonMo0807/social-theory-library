"""Isolated bundled chapter navigation, including all cross-section leads and scope changes."""
from collections import Counter,defaultdict
import os
from pathlib import Path
from unittest.mock import patch


def exercise(root,view,inspect,deny,eds,reader,targets,check):
    from catalog.services.academic_reading import ensure
    import chapter_thread_desk as local
    ensure(all(Path(m.__file__).resolve().is_relative_to(root) for m in (local,local.ct,local.ct.oc)),
           "outside_app")
    head,inputs=local.current()
    ensure(inputs and head["checkpoint"]==os.environ["THREAD_AUDIT"],"wrong_input")
    receipt=inputs[0]
    entries={ed:view.artifact(*v) for ed,v in receipt["books"].items()}
    visible=sorted(ed for ed,data in entries.items() if data["groups"])
    mode="chapter_threads"
    c=Counter()
    auth=local.authorized_volume
    def show(scope,**args):
        seen=[]
        def load(item,*params):
            ensure(item["edition"] in scope,"scope")
            seen.append(item["edition"])
            return auth(item,*params)
        with patch.object(local,"authorized_volume",side_effect=load):
            response=inspect(scope,mode=mode,**args)
        ensure(set(seen)<=set(scope) and len(set(seen))==len(seen),"unnecessary_volume")
        return response
    start=show([])
    ensure(sorted(e["id"] for e in start["shelf"])==visible and not start["blocks"],"wrong_shelf")
    deny(visible[:1],reader,mode=mode)
    deny(visible[:1]*2,mode=mode)
    deny(visible[:3],mode=mode)
    deny(targets[:1],mode=mode)
    deny(visible[:1],mode=mode,decision={})
    deny(["absent"],mode=mode)
    if os.environ.get("THREAD_PREVIOUS"):
        old=view.artifact(os.environ["THREAD_PREVIOUS"])
        same={ed for ed in receipt["books"] if old["books"].get(ed)==receipt["books"][ed]}
        different=set(receipt["books"])-same
        ensure(old["inputs"]["latest"]==receipt["inputs"]["latest"] and different and
               same and different<=set(visible),"wrong_delta")
        c.update(unchanged=len(same),rechecked=len(different))
        saved=dict(state=old["state"],counts=old["counts"],checkpoint=os.environ["THREAD_PREVIOUS"])
        changed=sorted(different)[:1]
        with patch.object(local,"last",return_value=saved):
            old_page=show(changed,query="连读")
        cursor=[old_page["cursor"][k] for k in ("ordinal","edition","stamp")]
        deny(changed,mode=mode,query="连读",cursor=cursor)
        new_page=show(changed,query="连读")
        ensure(old_page["stamp"]!=new_page["stamp"] and
               [row["id"] for row in old_page["blocks"]]==[row["id"] for row in new_page["blocks"]],
               "changed_original")
    def walk(eds,query):
        seen=set()
        cursor=None
        while True:
            check()
            result=show(eds,query=query,**({"cursor":cursor} if cursor else {}))
            for block in result["blocks"]:
                ensure(block["id"] not in seen,"duplicate")
                seen.add(block["id"])
                yield block
            if not result["cursor"]:
                return
            cursor=[result["cursor"][k] for k in ("ordinal","edition","stamp")]
            if not c["cursor"]:
                deny(eds,mode=mode,query=query+"*",cursor=cursor)
                deny(eds,mode="units",query=query,cursor=cursor)
            c.update(cursor=1)
    for ed in visible:
        data=entries[ed]
        groups=data["groups"]
        chapters=list(walk([ed],""))
        ensure([v["id"] for v in chapters]==[groups[k]["seal"] for k in sorted(groups,key=int)],"chapters")
        c.update(editions=1,chapters=len(chapters))
        routes=list(walk([ed],"跨节"))
        ensure(len(routes)==data["counts"]["paths"],"lost_paths")
        for row in routes:
            refs=defaultdict(str)
            for p in row["proofs"]:
                refs[p["role"]]+=p["exact"]
            word=refs["出发原词"]
            ensure(word and word==refs["另处原词"] and word in refs["出发原句"]
                   and word in refs["另处原句"] and refs["出发目录"] and refs["另处目录"],"changed_origin")
            if "初选依据" in refs:
                ensure(word in refs["初选依据"] and "机器拟问" in row["text"],"wrong_basis")
                c.update(drafts=1)
            else:
                ensure("初读标作问题" in row["text"] or "原文含问号" in row["text"],"invented_question")
            c.update(links=1)
        for k,g in groups.items():
            if g["counts"]["sections"]<2:
                continue
            tag="#"+str(int(k)+1)
            if g["counts"]["second"]:
                lines=list(walk([ed],tag))
                ensure(len(lines)==g["counts"]["lines"] and sum("待二读" in x["kind"] for x in lines)==
                       g["counts"]["missing"] and all(any(p["role"]=="顺读原句" for p in x["proofs"])
                       for x in lines),"coverage")
                c.update(sentences=len(lines),linked_lines=sum("机器拟问" in x["text"] for x in lines))
            for q,field in (("原文含问号","questions"),("初读标作问题","initial_questions")):
                # Whole original sentences only. Link search may also match the same phrase.
                results=list(walk([ed],tag+" "+q))
                found=[v for v in results if q in v["kind"]]
                ensure(len(found)==g["counts"][field],"incorrect_filter")
                c.update({field:len(found)})
        print("checked",c["editions"],c["links"],c["sentences"],flush=True)
    ensure(c["links"]==receipt["counts"]["paths"] and c["drafts"]==receipt["checks"]["from_draft"]
           and c["cursor"] and c["sentences"],"incomplete")
    if os.environ.get("PASSAGE_AUDIT"):
        from catalog.services.academic_reading import digest
        more=local.extra
        ensure(all(Path(m.__file__).resolve().is_relative_to(root) for m in (more,more.cp)),"outside_app")
        extra=more.current(head,inputs)
        ensure(extra and extra[0]["checkpoint"]==os.environ["PASSAGE_AUDIT"],"no_control")
        sample=sorted(extra[1]["books"])
        deny(sample[:1],reader,mode=mode,query="补查")
        deny(sample[:2],mode=mode,query="#9 补查 1")
        deny(sample[:1],mode=mode,query="补查 1")
        with patch.object(more,"last",return_value={}):
            missing=show(sample[:1],query="补查")
            ensure(not missing["blocks"] and "没有" in missing["message"],"stale_passages")
        with patch.object(more,"current",side_effect=[extra,None]):
            deny(sample[:1],mode=mode,query="补查")
        first=show(sample[:1],query="补查")["cursor"]
        with patch.object(more,"last",return_value={}):
            deny(sample[:1],mode=mode,query="补查",
                 cursor=[first[k] for k in ("ordinal","edition","stamp")])
        def lookup(block,role):
            return "".join(p["exact"] for p in block["proofs"] if p["role"]==role)
        for ed,roots in extra[1]["books"].items():
            for rk,pointer in roots.items():
                r=view.artifact(*pointer)
                tag=f"#{int(rk)+1} 补查"
                items=list(walk([ed],tag))
                spans={w[0]:w for w in r["windows"]}
                target=defaultdict(lambda:defaultdict(list))
                for path in r["leads"]:
                    target[path[4]][path[0]].append(path)
                ordered=sorted(target,key=lambda k:spans[k][1:4])
                ensure(len(items)==len(ordered)==r["counts"]["targets"],"wrong_card_count")
                for n,(block,k) in enumerate(zip(items,ordered,strict=True),1):
                    label=tag+" "+str(n)
                    text=lookup(block,"另处窗口")
                    valid=spans[k]
                    anchor,=[p for p in block["proofs"] if p["role"]=="另处窗口"]
                    ensure([anchor["page"],anchor["start"],anchor["end"]]==valid[1:4] and
                           digest(text)==valid[5] and "未核实" in block["text"] and
                           block["kind"].startswith(label+" · "),"wrong_passage")
                    ensure(block["passageDetail"]==label,"wrong_action")
                    detail=label+" @"+block["id"]
                    details=list(walk([ed],detail))
                    if not c["passage_cards"]:
                        deny([ed],mode=mode,query=label+" @"+"0"*64)
                        deny([ed],mode=mode,query=tag+" 9999 @"+block["id"])
                        ensure(details==list(walk([ed],label)),"different_numbered_view")
                        with patch.object(more,"last",return_value={}):
                            deny([ed],mode=mode,query=detail)
                    ensure(len(details)==len(target[k]),"lost_origin")
                    for detail,values in zip(details,[target[k][j] for j in sorted(target[k])],strict=True):
                        roles={p["role"] for p in detail["proofs"]}
                        ensure(lookup(detail,"另处窗口")==text and lookup(detail,"出发原句") and
                               lookup(detail,"另处完整原句 1") and lookup(detail,"计算相似度所用原文窗口 1")
                               and len([s for s in roles if s.startswith("出发依据 ")])==len(values)
                               and detail["text"].count("机器拟问 · ")==sum(bool(v[2]) for v in values)
                               and len({p["key"] for p in detail["proofs"]})==len(detail["proofs"]),"mixed_basis")
                        for i in range(1,len(values)+1):
                            proof=lookup(detail,"出发依据 "+str(i))
                            ensure(proof and proof in lookup(detail,"出发原句"),"moved_proof")
                        c.update(passage_pairs=1,passage_leads=len(values))
                    c.update(passage_cards=1)
                print("supplement",len(items),c["passage_leads"],flush=True)
        ensure(c["passage_leads"]==extra[1]["counts"]["candidates"] and
               c["passage_cards"]==extra[1]["counts"]["targets"],"dropped")
        c.update(passage_dual=sum(1 for _ in walk(sample[:2],"补查")))
        ensure(c["passage_dual"]==c["passage_cards"],"wrong_dual")
        batch=show(sample[:2],query="补查")
        cur=[batch["cursor"][k] for k in ("ordinal","edition","stamp")]
        second=show(sample[:2],query="补查",cursor=cur)
        card=second["blocks"][0]
        check_page=show([card["proofs"][0]["edition"]],query=card["passageDetail"]+" @"+card["id"])
        ensure(check_page["blocks"] and second==show(sample[:2],query="补查",cursor=cur),"back_navigation")
        c.update(restore_batch=1)
    a=show(visible[:2])
    ensure(a==show(visible[:2][::-1]),"ordering")
    with patch.object(local,"last",return_value={}):
        closed=show([])
        ensure(not closed["shelf"] and not closed["blocks"] and "尚无匹配" in closed["message"],"missing")
    with patch.object(local,"current",side_effect=[(head,inputs),({},None)]):
        deny(visible[:1],mode=mode)
    ensure(show([])==start,"wrong_restore")
    return dict(receipt=head["checkpoint"],counts=dict(c))
