"""Read-only Mac projection. No local summary survives a changed source or restriction."""
from hashlib import sha256
from pathlib import Path
from time import monotonic
import subprocess

from catalog.models import Work
from catalog.services.academic_reading import authorized_volume, ensure, digest
from catalog.services.academic_links import vocabulary
from catalog.services.academic_wiki import page_link
from catalog.services.retrieval import discourse_notes as notes
from common.capabilities import Capability, has_capability
from reading.research import access_for, citation_reader

from blind_review import current_scope, read, verify_directory, BASE

REVIEW="47317948e433d218b9c3b16c0451904ff8a725cd4216fc915e17d69940e61a59"
ROLE={"supports":"依据","opposes":"异议","qualifies":"限定","context":"背景"}
PRED={v:k for k,v in notes.dr.EDGES.items()}
FLAGS={"incompatible_dispositions":"机器分类互相冲突，已隔离",
       "open":"原文或片段待补读","unresolved_voice_or_polarity":"声音或极性未明",
       "read_boundary":"检查前后断句","verify_attribution":"检查引述",
       "possible_polarity_conflict":"否定范围可能有出入","check_limits":"核限定",
       "negative_scope":"核否定范围","other_voice":"发言句式与机器判断不一致",
       "check_reported_speaker":"转述人待核","reported_and_response":"区分转述与回应",
       "direction":"关系方向不明","multiple_frames":"含多种发言句式",
       "revisit_omitted_context":"回看未引的异议、修正或限定","check_disagreement":"两遍判断存在差别",
       "scope_without_separate_evidence":"范围没有独立出处","incomplete_exemplar":"研究范例信息不全",
       "check_page_continuity":"核跨页衔接","missing_speaker":"未核姓名","possible_report":"可能有转述"}
PENDING={"before_window":"需补前一窗口","unresolved":"方向不清","read_together":"需合读",
         "incomplete_endpoint":"一端待补读","missing_basis":"没有理由","broken_boundary":"前句可能未完"}


def labels(record):
    return "、".join(dict.fromkeys(FLAGS[k] for k in record["review_flags"] if k in FLAGS))


VOICE_PLAN="9c6223c74c3f43e7ed2c1020f900b77eccbaa1ab3f71995a6c03072cb9ae4d20"
VOICE_RESULTS="5546cabda13f41b7cc5ac82c7590ee1040f82d5ecab7efc39556be6dbc048226"
WORDS="63cec93d28cfedba50cdfda43fd7b5597c1704ee06e0f5cbb6b05bf904cf0016"


def comparison_rows(book,plan,model,reading,sample,by_proof):
    """Show alternative readings side by side. Agreement has no effect on ranking."""
    from context_desk import artifact
    verify_directory(BASE/"discourse-1")
    expected=read("discourse-1/voice-sources-answers-1.json",VOICE_RESULTS)
    natural=read("discourse-1/words-replies-1.json",WORDS)
    direct={rid:[a,b] for rid,a,b in natural["observations"]}
    ensure(len(direct)==len(natural["observations"])==expected["totals"]["sentences"],"word_slots")
    protocol=read("discourse-1/voice-sources-1.json",VOICE_PLAN)
    ensure(expected["plan"]==VOICE_PLAN and model==protocol["model"]
           and len(expected["receipts"])==len(protocol["books"])==4,"different_study")
    n,stamp=expected["receipts"][sample]
    ensure(n==protocol["books"][sample],"different_order")
    row=artifact(stamp)
    ensure(row["snapshot"]==book.snapshot and row["plan"]==VOICE_PLAN and row["human_review"] is None,
           "stale_assessment")
    index=reading["pair"][0]
    part=plan["parts"][index]
    body,proofs=notes.dr.prepare(book,plan,index)
    section=next(notes.dr.portions(body))
    ensure(row["part"]==part["proof"] and row["section"]==notes.dr.identity(section,book,part,model)
           and len(row["slots"])==len(section["focus"]),"changed_section")
    for slot,(sid,_,text) in zip(row["slots"],section["focus"],strict=True):
        proof=proofs[sid]
        rid=proof["id"]
        prior=by_proof[rid]
        ensure(slot["source"]==rid and slot["slot"]==sid and book.verify(proof)==[text]
               and slot["prior"][0]==[prior["voice"],prior["polarity"]]
               and slot["review_required"] and not slot["publication_eligible"]
               and not slot["retrieval_eligible"],"unbound_assessment")
        labels=[*slot["prior"],*slot["options"]]
        ensure(len(labels)==4 and all(v in notes.dr.VOICES and p in notes.dr.POLARITY for v,p in labels)
               and slot["conflict"]==(len(set(map(tuple,labels)))>1),"malformed_assessment")
        a,b=direct[rid]
        ensure(all(v in notes.dr.VOICES and p in notes.dr.POLARITY for v,p in (a,b)),"word_categories")
        caption="中文选项换序后有分歧" if a!=b else ("中文判读仍有未明项" if "未明" in a else "中文判读一致，仍待核")
        labels=[a,b,*labels]
        fields=["中文选项","调换中文次序","初读","列出选项","字母编码","调换字母含义"]
        yield rid,caption,"\n".join(f"{k}　{v} · {p}" for k,(v,p) in zip(fields,labels,strict=True))


def render(book,plan,block,model,title,mode,sample=None):
    args=(book,plan,block["pair"],block["readings"],model,block["answer"])
    note=notes.inspect_note(*args)
    graph=notes.project(*args,inspect_rejected=True)
    ensure(digest(note)==block["note"] and digest(graph.nodes)==block["graph"],"stale_projection")
    refs={k:v for r in block["readings"] for k,v in r["proofs"].items()}
    rows=graph.collection(kind="discourse")
    by_proof={r["proof"]:r for r in rows}
    pending={r["node"]:r for part in block["readings"] for r in part["unresolved"]}
    ed=book.source["edition"]
    def proof(rid,role):
        ref=refs[rid]
        row=by_proof[rid]
        text,=book.verify(ref)
        return dict(key=rid,url=page_link(ref),exact=text,role=role,
                    voice="机器初读 · "+row["voice"]+" · "+row["polarity"],
                    page=ref["segments"][0]["page_number"],edition=ed)
    details=f'{len(rows)} 个句段 · {len(graph.collection(kind="relation"))} 条关系建议'
    item=dict(id=ed,title=title,info=details,url=page_link(refs[rows[0]["proof"]]))
    output=[]
    if mode=="voices":
        for n,(rid,caption,text) in enumerate(comparison_rows(book,plan,model,block,sample,by_proof),1):
            output.append(dict(id=by_proof[rid]["id"],title=f"{title} · {n}",kind=caption,
                               text=text,proofs=[proof(rid,"原句")]))
    elif mode=="notes":
        if "unit" in note:
            u=note["unit"]
            text=[u["statement"],"范围　"+(u["scope"] or "待核"),"待查　"+u["check"],labels(u)]
            output.append(dict(id=u["id"],title=u["question"],kind="机器拟问 · "+u["kind"]+
                " · "+u["voice"]+" · "+u["stance"],text="\n".join(filter(None,text)),
                proofs=[proof(r["ref"]["id"],ROLE[r["role"]]) for r in u["evidence"]]))
        else:
            output.append(dict(id=note["input"],title=title,kind="待补读",text=note["reason"],proofs=[]))
    elif mode=="edges":
        for r in graph.collection(kind="relation"):
            output.append(dict(id=r["id"],title=title,kind="后句对前句 · "+PRED[r["predicate"]]+" · 方向和理由待核",
                               text=r["reason"],proofs=[proof(r["refs"][1],"前句"),proof(r["refs"][0],"后句")]))
    else:
        for n,r in enumerate(rows,1):
            p=pending.get(r["id"])
            if mode=="check" and not (r["review_flags"] or p):
                continue
            reasons=[labels(r)]
            if p:
                reasons.append(PENDING[p["reason"]])
            signs=[book.verify(refs[k])[0] for k in r["signals"].values()]
            if signs:
                reasons.append("原文标志　"+"、".join(dict.fromkeys(signs)))
            for frame in r["frames"]:
                words=[book.verify(refs[k])[0] for name,k in frame["spans"].items() if name in ("speaker","verb")]
                if words:
                    reasons.append("发言句式　"+" · ".join(words))
            output.append(dict(id=r["id"],title=f"{title} · {n}",kind="、".join(r["functions"]),
                               text="\n".join(filter(None,reasons)) or "需人工复核",
                               proofs=[proof(r["proof"],"原句")]))
    return item,output


def open_readings(user,request):
    def access():
        if not user.is_authenticated or not user.is_active or not all(has_capability(user,c) for c in
                (Capability.MANAGE_SEARCH_RUNTIME,Capability.VIEW_EVIDENCE)):
            raise PermissionError
        return access_for(citation_reader(user))
    statuses=access()
    mode=request.get("section")
    chosen=request.get("editions",[])
    q=request.get("query","")
    ensure(mode in ("notes","edges","all","check","voices") and type(q) is str and len(q)<=500
           and type(chosen) is list and len(chosen)<=2 and all(type(k) is str for k in chosen)
           and not set(request)-{"op","discourse","editions","query","section"},"unsupported")
    verify_directory(BASE)
    data=read("discourse-review-1.json",REVIEW)
    ensure(data["version"]==notes.VERSION and len(data["scope"])==58 and
           data["code"]==sha256(Path(notes.__file__).read_bytes()).hexdigest(),"protocol")
    current_scope(data["scope"],statuses)
    def active():
        ensure(digest(vocabulary(set(data["works"])))==data["lexicon"],"changed_lexicon")
    active()
    selected=set(chosen)
    editions={b["source"]["edition"] for b in data["blocks"]}
    ensure(len(editions)==len(data["blocks"])==4 and selected<=editions,"unavailable_edition")
    shelf=[]
    out=[]
    from compilation_status import request as operator
    next_sample=0.
    def check():
        nonlocal next_sample
        if operator(BASE)!="release":
            raise InterruptedError("paused")
        if monotonic()>=next_sample:
            try:
                level=subprocess.check_output(["/usr/sbin/sysctl","-n",
                    "kern.memorystatus_vm_pressure_level"],timeout=2).strip()
            except (OSError,subprocess.SubprocessError):
                level=b"unavailable"
            if level not in (b"1",b"2"):
                from compilation_status import append
                append(BASE,"discourse-pauses.jsonl",dict(reason="pressure",level=level.decode("ascii","replace")))
                raise InterruptedError("pressure")
            next_sample=monotonic()+1.
    for sample,block in enumerate(data["blocks"]):
        source=block["source"]
        ensure(data["scope"].get(source["edition"])==source["revision"],"changed")
        book=authorized_volume(source,statuses,check)
        plan=book.plan(check,780)
        title=Work.objects.values_list("title",flat=True).get(pk=source["work"])
        item,rows=render(book,plan,block,data["model"],title,mode,sample)
        shelf.append(item)
        if selected and item["id"] not in selected:
            continue
        out.extend(r for r in rows if not q.strip() or any(q.strip() in p["exact"] for p in r["proofs"]))
    active()
    check()
    current_scope(data["scope"],access())
    if mode=="voices":
        count=sum(v["kind"]=="中文选项换序后有分歧" for v in out)
        return dict(shelf=shelf,hits=[],blocks=out,stamp=WORDS,
            message=f"发言者与肯否 · {len(out)} 句中 {count} 句随中文选项顺序改变。下列各次由同一模型判读，均待人工核对。")
    return dict(shelf=shelf,hits=[],blocks=out,stamp=REVIEW,
        message=f"本机试读 · {len(out)} 项。仅查所列原句。机器对发言者和否定的判断不稳定，均须回原页核读。")
