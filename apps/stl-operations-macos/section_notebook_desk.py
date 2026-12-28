"""Chapter navigation for a fully covered *interval*, not a claim to have read a chapter."""
from collections import Counter

from catalog.services.academic_reading import ensure
from catalog.services.retrieval import section_notebook as sn
from context_desk import artifact
from continuous_desk import pieces


def cards(book,title,page,view,query,check):
    data,refs=page
    stats=data["counts"]
    section=data["run"]+1
    tag=f"区间 {section} · "
    selected=data["blocks"]
    order=list(dict.fromkeys(uid for line in data["sentences"] for uid,k,role in line["uses"]))
    ensure(set(order)==selected.keys(),"lost_note")
    number={uid:i for i,uid in enumerate(order,1)}
    msg=[f'逐句二读 {stats["lines"]} 句，形成 {stats["units"]} 项机器草稿。'
         f'已复读 {stats["reviewed"]} 项，{stats["shared"]} 处摘录被多项使用。',
         f'{stats["revisit"]} 句待补读，{stats["holds"]} 项未通过结构核验，'
         f'{stats["open_notes"]} 个片段另有待查说明。']
    if data["hazards"] or data["gaps"] or data["empty"]:
        msg.append("有结构或原文疑点。请回原页核目录、缺页和段落边界。")
    summary=[]
    for label,ref in (("首句",data["sentences"][0]["proof"]),("末句",data["sentences"][-1]["proof"])):
        summary.extend(pieces(book,refs[ref],label))
    if not query:
        yield dict(id=data["id"],title=title,kind=tag+"覆盖与缺口",text="\n".join(msg),proofs=summary)
    seen=set()
    for i,line in enumerate(data["sentences"],1):
        check()
        original=refs[line["proof"]]
        if line["state"] in ("待补读","原文异常"):
            if not query or query in line["state"] or query in "".join(book.verify(original)):
                yield dict(id=line["proof"],title=title,kind=tag+f'第 {i} 句 · '+line["state"],
                           text="原句仍在。先核对上下文及排版，再决定能否引用。",
                           proofs=list(pieces(book,original,"待核原句")))
        for uid,_,_ in line["uses"]:
            if uid in seen:
                continue
            seen.add(uid)
            unit=view.graph.nodes[uid]
            block=selected[uid]
            labels=[tag+f"稿 {number[uid]}",unit["kind"]]
            if block["changed"]:
                labels.append("作用分歧")
            if not block["second"]:
                labels.append("待复读")
            text=["机器拟问 · "+unit["question"],"待核释义 · "+unit["statement"],
                  "拟定范围 · "+(unit["scope"] or "未明"),"发言和证据作用均待核。箭头从提取指向复读。"]
            proofs=[]
            used=set()
            words=[]
            for j,(rid,first,second) in enumerate(block["selected"],1):
                check()
                roles=sn.ROLES[first]+" → "+(sn.ROLES[second] if second else "待复读")
                peers=sorted(number[k] for k in data["shared"].get(rid,[]) if k!=uid)
                if peers:
                    text.append(f"摘录 {j} 另见稿 "+"、".join(map(str,peers))+"，共用摘录须分别核对。")
                proofs.extend(pieces(book,refs[rid],f"摘录 {j} · "+roles))
                used.add(rid)
                words.append("".join(book.verify(refs[rid])))
            for j,(rid,role) in enumerate(block["extra"],1):
                proofs.extend(pieces(book,refs[rid],f"复读另提 {j} · "+sn.ROLES[role]))
                words.append("".join(book.verify(refs[rid])))
            for j,parent in enumerate(data["sentences"],1):
                rid=parent["proof"]
                if rid not in used and any(k==uid for k,_,_ in parent["uses"]):
                    proofs.extend(pieces(book,refs[rid],f"第 {j} 句 · 完整原句"))
                    words.append("".join(book.verify(refs[rid])))
            if not query or any(query in v for v in labels+text+words+[p["role"] for p in proofs]):
                yield dict(id=block["block"],title=title,kind=" · ".join(labels),text="\n".join(text),proofs=proofs)


def pages(book,title,queue,records,view,report,reviewed,query,check):
    ed=book.source["edition"]
    result={}
    if reviewed:
        entry=reviewed["books"][ed]
        ensure(entry["snapshot"]==book.snapshot and entry["graph"]==report["books"][ed]["graph"] and
               not entry["bindings"].keys() & entry["held"].keys(),"wrong_review")
        result=sn.review.reopen(book,records,entry["bindings"],reviewed["model"],artifact,check)
    atlas=artifact(queue["atlas"])
    plan=book.plan(check,780)
    jobs={p["input"]:i for i,run in enumerate(queue["runs"]) for p in run["packets"]}
    coverage=Counter()
    for r in records:
        coverage[jobs[r["source"]["initial"]]]+=r["stop"]-r["start"]
    for i,run in enumerate(queue["runs"]):
        check()
        if 0<coverage[i]==run["counts"]["lines"]:
            page=sn.build(book,plan,atlas,queue,i,records,view,result,check)
            ensure(page,"unavailable")
            yield from cards(book,title,page,view,query,check)
