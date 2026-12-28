"""Question-led chapter rereading in the existing private reading desk."""
from hashlib import sha256
from pathlib import Path

from catalog.services.academic_reading import digest, ensure
from catalog.services.retrieval import chapter_inquiry as iq, chapter_dialogue, section_recall, wiki_match
from catalog.services.retrieval import inquiry_locations as il
from blind_review import BASE, read, verify_directory
from continuous_desk import receipts, pieces, AUDIT
from context_desk import artifact

PLAN = "de7bb02adb41af5c2c22cf55cb28a988d6c562f469fc79d9a4a8a3ed963867c4"
RESULTS = "b725dd4527d33026a94c0f4935cb02d745ceb11bf92a68c9dcb9f381c48c7fa5"
REVIEW = "f05dfbbb1bf4f74aaa35ad8cf19aa98d6fc40df7f90d994d01073777ef3bd597"
USES = {k:v for v,k in iq.USES.items()}
ISSUES = dict(insufficient="缺直接依据",outside_basis="本段依据与另处混用",overlap="同一引据重叠",
              speaker_not_unique="称谓不能唯一定位",unresolved_quote="引文无法逐字唯一定位",no_reason="缺引据说明")
OLD = dict(proposed="原提纲待核",empty="原提纲缺证",held="原提纲暂缓")


def rebuild(book,lines,index,spec,visits,study,check):
    verify_directory(BASE/"inquiry-2")
    manifest = read("inquiry-2/plan.json",PLAN)
    answers = read("inquiry-2/answers.json",RESULTS)
    audit = read("inquiry-2/audit.json",REVIEW)
    ledger,plans,_,summary,_ = receipts()
    ed = book.source["edition"]
    slot = str(index["books"][ed]["ordinal"])
    stages = manifest["protocol"]
    model = index["model"]
    modules = (iq,iq.focus,iq.focus.cn,iq.focus.cr,iq.review,chapter_dialogue,section_recall,wiki_match,iq.clauses)
    ensure(answers["plan"]==audit["plan"]==PLAN and audit["answers"]==RESULTS and
           audit["state"]==answers["state"]=="private_review" and stages["scope"]==AUDIT and
           stages["source"]==study["readings"] and stages["inventory"]==spec["scope"] and
           stages["batch"]==visits["batch"] and stages["initial"]==ledger["plan"] and
           model==summary["model"]==stages["model"] and
           stages["files"]==[sha256(Path(m.__file__).read_bytes()).hexdigest() for m in modules],"protocol")
    w = iq.ClauseRange(book,lines,check)
    selected = manifest["books"][slot]
    ensure(selected["snapshot"]==book.snapshot and selected["edition"]==ed and
           selected["selection"]==w.seal,"source")
    probes = w.probes(plans["books"][slot],summary["books"][slot],model,artifact,check)
    checked = []
    for q,case,(handle,stamp,expected) in zip(probes,selected["questions"],answers["books"][slot],strict=True):
        check()
        ensure(case["source"]==q.source and case["key"]==q.key and case["previous"]==q.old_state and
               case["selection"]==digest(vars(q)) and case["input"]==handle==w.request(q,model)[0],"question")
        answer = artifact(handle,stamp)
        ensure(digest(w.bind(q,model,answer))==expected,"wrong_reading")
        checked.append((q,answer))
    view,entries = w.project(checked,model,check)
    ensure(digest(view.dependency_map())==audit["books"][slot]["dag"],"changed_graph")
    ensure(audit["navigation"]==[sha256(Path(m.__file__).read_bytes()).hexdigest()
                                 for m in (il,il.speech)],"navigation_protocol")
    nav = il.Locations(w,checked,model,check)
    ensure(nav.stamp==audit["books"][slot]["navigation"],"navigation")
    return w,entries,view,nav


def browse(book,title,lines,inputs,query,check):
    import voice_scope_desk as speech
    w,entries,view,nav = rebuild(book,lines,*inputs[:4],check)
    locations,continued=speech.for_questions(book,entries,check)
    index = {entry["decision"]["input"]:j for j,entry in enumerate(entries,1)}
    for j,entry in enumerate(entries,1):
        check()
        q = entry["probe"]
        v = entry["decision"]
        old = artifact(q.key,q.source)["reply"]
        parts,quotes = [],[]
        text = ["机器拟问 · "+q.question, OLD[q.old_state]+" · "+old["释义"]]
        other = {index[k] for k in nav.other_questions(v["input"])}
        exact = {index[k] for k in nav.other_questions(v["input"],exact=True)}
        review = nav.by_input[v["input"]]
        def attach(ref,label):
            lines = list(pieces(book,ref,label))
            # Adjacent page numbers and a shared role can belong to unrelated sentences.
            parts.extend(dict(p,reference=ref["id"],segment=i) for i,p in enumerate(lines))
            quotes.append("".join(p["exact"] for p in lines))
        if entry["claim"]:
            block = view.graph.nodes[entry["claim"]]
            text.extend(["本次待核释义 · "+block["statement"],
                         "机器判断为"+v["stance"]+"，推测发言者为"+v["suggested"]+"，归属未确认。"])
            if v["scope"].strip():
                text.append("机器所述范围 · "+v["scope"])
        else:
            text.append("暂缓连线 · "+"、".join(ISSUES[k] for k in v["issues"]))
        if v["gap"].strip():
            text.append("仍需核对 · "+v["gap"])
        if v["explanation"].strip():
            text.append("机器说明 · "+v["explanation"])
        shown = set()
        linked = set()
        pairs = {}
        for k,p in enumerate(v["proofs"],1):
            role = ("另处" if p["remote"] else "本段")+" · "+USES[p["role"]]+"提议"
            attach(p["ref"],f"{k} · "+role)
            uid = p["parent"]["id"]
            if uid not in shown:
                shown.add(uid)
                attach(p["parent"],f"{k} · 完整原句")
            for node,fields in continued[p["ref"]["id"]]:
                number=pairs.setdefault(node["id"],len(pairs)+1)
                text.append(f"引据 {k} 在跨句引语 {number} 内。")
                if node["id"] in shown:
                    continue
                shown.add(node["id"])
                text.append(speech.explain(node,fields))
                for key,label in speech.QUOTED.items():
                    if key in fields:
                        attach(fields[key],f"跨句引语 {number} · "+label)
            for relation,frame,fields in speech.local_evidence(book,p,locations):
                number=speech.scope.record_id(book,p["parent"],frame)
                text.append(f"引据 {k} · {relation}。"+speech.summarize(frame))
                if number in linked:
                    continue
                linked.add(number)
                for key,ref in fields.items():
                    attach(ref,f"独立核读 {len(linked)} · "+speech.ROLES[key])
        if review["generic"]:
            text.append("机器给出的是泛称，不能凭此认定发言者。")
        if not review["frames"] and not linked and not pairs:
            text.append("此处未检出完整的发言结构，需回原句核对。")
        for k,frame in enumerate(review["frames"],1):
            for name,label in (("speaker","称谓"),("reporting","转述动词"),("proposition","所述内容"),
                               ("negative","否定词"),("reaction","后续回应")):
                if name in frame["parts"]:
                    attach(frame["parts"][name],f"原文发言线索 {k} · "+label+"待核")
        if v["speaker"]:
            attach(v["speaker"],"机器所填称谓在依据句中的位置，发言者待核")
        if not entry["claim"]:
            for i in q.original:
                ref = lines[i].row.proof
                if ref["id"] not in shown:
                    attach(ref,"本段待查")
                    shown.add(ref["id"])
        for i in v["revisit"]:
            ref = lines[i].row.proof
            if ref["id"] not in shown:
                attach(ref,"另需核对的限定或异议线索")
                shown.add(ref["id"])
        if exact:
            text.append("同一分句还见本书问题 · "+"、".join(str(i) for i in sorted(exact)))
        if other-exact:
            text.append("共用原句，所选分句不同 · "+"、".join(str(i) for i in sorted(other-exact)))
        text.append(f"同书试读范围内有 {q.candidates} 句与问题部分字词重合，本次另看 {len(q.outside)} 句。")
        text.append("本次按作用择取分句。未选的材料仍可从原页核读。")
        if any(f in entry["flags"] for f in ("image_gap","structure_review","open_right","quote_continues",
                                              "unmatched_close","nested","quoted_before")):
            text.append("请回原页检查图版、结构或引语边界。")
        label = "待核工作稿" if entry["claim"] else "待补读"
        if not query or any(query in s for s in [label,*text]) or any(query in s for s in quotes):
            yield dict(id=v["input"],title=f"{title} · 问题 {j}",kind=label+" · 不用于正式检索",
                       text="\n".join(text),proofs=parts)
