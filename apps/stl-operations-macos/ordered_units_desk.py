"""Reopen source-first second readings in the installed desk's chapter workflow."""
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from catalog.models import Work
from catalog.services.academic_reading import authorized_volume,digest,ensure
from catalog.services.academic_wiki import page_link
from catalog.services.academic_links import MentionIndex,vocabulary
from catalog.services.retrieval import ordered_recall as follow
from catalog.services.retrieval import ordered_review as review
from catalog.services.retrieval import review_cues
from catalog.services.research import reading_context, context_backlinks, context_reread as reread
from catalog.services.research import context_retry as retry, context_changes as changes, context_review as claims
from catalog.services.retrieval import claim_witness as witness
from catalog.services.retrieval import argument_comparison as compare
from catalog.services.retrieval import ordered_compilation as oc,report_book as paging
from blind_review import BASE,last
from context_desk import artifact
from chapter_catalog import MANIFEST,read,allowed,current_operator
from continuous_desk import pieces
from ordered_desk import latest,SHELF

LOG=BASE/"ordered-units.status.jsonl"
REVIEW_LOG=BASE/"ordered-review.status.jsonl"
CANDIDATE=BASE/"ordered-units.candidate.jsonl"
CHECKED=BASE/"ordered-units.checked.jsonl"
WITNESS=BASE/"witness-shelf.status.jsonl"
ROLES={v:k for k,v in oc.FUNCTIONS.items()}
REVIEW_ROLES=dict(ROLES,context="背景",unrelated="无关",exception="例外",uncertain="未明")
FLAGS=dict(changed_role="作用分歧",new_restriction="另有限定、异议或修正",new_basis="另有依据",
           no_direct_basis="未见直接依据",check_meaning="释义待核",inconsistent="判读内部不一致",
           changed_voice="归属分歧",changed_stance="语气分歧",voice_unanchored="发言人缺定位",
           scope_to_read="另有范围线索",scope_not_found="范围未定位")
LIMIT=6


def current():
    page=last(LOG)
    ensure(page and page["state"]=="review_only","no_compilation")
    log,source,live=latest()
    report=artifact(page["checkpoint"])
    stages=[sha256(Path(m.__file__).read_bytes()).hexdigest()
            for m in (oc,oc.clauses,oc.cr,oc.progress,oc.progress.rq)]
    ensure(report["shelf"]==SHELF and report["code"]==stages and report["state"]==page["state"]
           and report["model"]==source["model"] and report["reading"]==page["reading"]
           and report["counts"]==page["counts"] and report["books"].keys()<=live["books"].keys(),"protocol")
    return page,log,report,source,live


def increment(active):
    """Expose only checked, additive changes. The current study, reviews and routes stay pinned."""
    from catalog.services.retrieval import section_notebook
    head,log,prior,source,live=active
    receipt=last(CHECKED)
    pending=last(CANDIDATE)
    if not receipt or not pending or receipt["parent"]!=head["checkpoint"] or (
            receipt["candidate"]!=pending["checkpoint"]):
        return None
    audit=artifact(receipt["audit"])
    report=artifact(receipt["candidate"])
    code=[sha256(Path(m.__file__).read_bytes()).hexdigest() for m in (section_notebook,oc)]
    ensure(audit["current"]==head["checkpoint"]==pending["parent"] and
           audit["candidate"]==pending["checkpoint"] and audit["status"]=="machine_candidate" and
           audit["code"]==code and audit["scope"]==len(source["index"]) and
           audit["coverage"]["annotated"]==report["counts"]["covered"] and
           audit["coverage"]["proposals"]==report["counts"]["proposals"] and
           audit["increment"].get("lines",0)==report["counts"]["covered"]-prior["counts"]["covered"] and
           audit["increment"].get("notes",0)==report["counts"]["proposals"]-prior["counts"]["proposals"] and
           audit["promoted"] is False and report["state"]==pending["state"]=="review_only" and
           report["reading"]==pending["reading"] and report["counts"]==pending["counts"] and
           all(report[k]==prior[k] for k in ("code","shelf","model")) and
           prior["books"].keys()<=report["books"].keys()<=live["books"].keys(),"wrong_candidate")
    for ed,data in prior["books"].items():
        candidate=report["books"][ed]
        ensure(candidate["snapshot"]==data["snapshot"] and
               set(map(tuple,data["bindings"]))<=set(map(tuple,candidate["bindings"])),"lost_source")
    return pending,log,report,source,live


def rebuild(book,doc,inputs,check):
    _,_,report,source,live=inputs
    ed=book.source["edition"]
    entry=report["books"][ed]
    idx=source["index"][ed]
    plan=book.plan(check,780)
    atlas=artifact(doc["atlas"])
    queue=artifact(idx["queue"])
    ledger=artifact(live["books"][ed])
    used=artifact(entry["ledger"])
    ensure(book.snapshot==idx["snapshot"]==entry["snapshot"]==queue["snapshot"]
           and queue["atlas"]==doc["atlas"] and queue["model"]==report["model"]
           and used["replies"].items()<=ledger["replies"].items()
           and ledger==oc.progress.project(queue,atlas,artifact(idx["legacy"]),ledger["replies"]),
           "wrong_reading")
    return oc.replay(book,plan,atlas,queue,ledger,entry,artifact,check)


def witness_head(active):
    """Optional readback only. An expired selection cannot change the underlying notebook."""
    head=last(WITNESS)
    if not head:
        return None
    pending,checked=last(CANDIDATE),last(CHECKED)
    if (head["candidate"]!=pending.get("checkpoint") or head["candidate"]!=checked.get("candidate")
            or checked.get("parent")!=active[0]["checkpoint"] or pending.get("parent")!=checked["parent"]):
        return None
    report=artifact(head["checkpoint"])
    plan=artifact(head["plan"])
    inputs=report["inputs"]
    if (inputs["review"]!=last(REVIEW_LOG).get("checkpoint") or
            inputs["code"]!=[sha256(Path(m.__file__).read_bytes()).hexdigest()
                             for m in (witness,review,witness.origin)]):
        return None
    ensure(inputs==plan["inputs"] and report["plan"]==head["plan"] and inputs["active"]==checked["parent"]
           and inputs["candidate"]==head["candidate"] and inputs["audit"]==checked["audit"]
           and inputs["model"]==active[2]["model"] and inputs["scope"]==len(active[3]["index"])
           and report["state"]=="diagnostic_only" and report["expert_judgment"] is None,
           "different_readback")
    return head["checkpoint"],report,plan


def readback(book,record,entry,trial,group,text,proofs):
    uid=entry["unit"]["id"]
    ed=book.source["edition"]
    _,report,plan=trial
    sample=plan["chosen"].get(ed,{}).get(uid)
    if not sample:
        return []
    ensure(sample[0]==group,"different_group")
    if uid in report["held"]:
        text.append("原句复查 · 回答截断，未判读。")
        return []
    handle,sig,expected=report["books"][ed][uid]
    row=witness.bind(book,record,entry,report["inputs"]["model"],artifact(handle,sig))
    ensure(row["id"]==expected and sample[1]==handle and row["unit"]==uid,"changed_readback")
    text.append("原句复查 · 机器建议供核页，发言、范围和论证作用待核。")
    shared=sum(h==handle and s==sig for h,s,_ in report["books"][ed].values())
    if shared>1:
        text.append(f"共用复查回答 · 本版 {shared} 项稿件使用了同一次回答，只能算一次机器判读。")
    if "clause" not in row["positions"]:
        text.append("选出的文字不止一处。" if row["states"]["clause"]=="multiple" else "未选出关键分句。")
    if "inconsistent" in row["flags"]:
        text.append("机器的整段判断与选句冲突。保留初稿，复查选句未列入依据。")
        return []
    labels={"sentence":"复查所在原句","clause":"复查分句","actor":"发言原词待核","scope":"限定原词待核"}
    # Avoid asking the operator to read the same slice twice. Keep its existing role.
    for key,label in labels.items():
        location=row["positions"].get(key)
        if not location:
            continue
        for p in pieces(book,location,label):
            prev=next((v for v in proofs if all(p[k]==v[k] for k in ("page","start","end"))),None)
            if prev:
                prev["role"]+=" · "+label
            else:
                proofs.append(p)
    return list(row["positions"].values())


def browse(book,title,records,view,query,check,trial=None,group="old"):
    for record in records:
        check()
        keys={r["id"]:r for r in record["context"]}
        for entry in record["entries"]:
            unit=entry["unit"]
            ensure(unit["id"] in view.notes and unit["id"] in view.graph.nodes,"withdrawn")
            text=["机器拟问 · "+unit["question"],"待核释义 · "+unit["statement"],
                  "机器推测为"+unit["suggested_voice"]+"，语气为"+unit["stance"]+"。发言归属未确认。"]
            if unit["scope"].strip():
                text.append("拟定范围 · "+unit["scope"])
            else:
                text.append("范围待核 · 未提取到适用范围，请核对对象、时地和比较条件。")
            if unit["revisit"]:
                text.append("限定待核 · 请回读有条件、异议或其他疑点的原句。")
            if "retry_of" in record["source"]:
                text.append("单句补读 · 首次输出截断，本次保留整句重读。")
            if record["check"].strip():
                text.append("本段待查 · "+record["check"])
            proofs=[]
            seen=set()
            for i,p in enumerate(entry["selected"],1):
                proofs.extend(pieces(book,p["ref"],f"{i} · "+ROLES[p["role"]]+"提议"))
                parent=p["parent"]
                if parent["id"] not in seen and parent!=p["ref"]:
                    proofs.extend(pieces(book,parent,f"{i} · 完整原句"))
                seen.add(parent["id"])
            for k in unit["revisit"]:
                if k in seen:
                    text.append("所选原句还有未单列的限定或异议线索，请核对整句。")
                else:
                    proofs.extend(pieces(book,keys[k],"待补读的上下文"))
            extra=readback(book,record,entry,trial,group,text,proofs) if trial else []
            if not query or any(query in t for t in text) or query in unit["kind"] or any(
                    query in "".join(book.verify(r)) for r in
                    [*(p["parent"] for p in entry["selected"]),*(keys[k] for k in unit["revisit"]),*extra]):
                yield dict(id=unit["id"],title=title,kind=unit["kind"]+" · 机器工作稿",
                           text="\n".join(dict.fromkeys(text)),proofs=proofs)
        missing=[r for r in record["coverage"] if not r["uses"] or r["state"]=="原文异常"]
        if missing or record["holds"]:
            proof=[]
            whole=[]
            unseen=missing if not record["holds"] else record["coverage"]
            for r in unseen:
                ref=keys[r["id"]]
                whole.append("".join(book.verify(ref)))
                proof.extend(pieces(book,ref,r["state"]+" · 初读"+r["label"]))
            text=[f"本段 {len(missing)} 句未采用或原文异常，{len(record['holds'])} 项未通过结构核验。"]
            if record["check"].strip():
                text.append("机器待查 · "+record["check"])
            if not query or any(query in t for t in whole+text):
                yield dict(id=record["id"],title=title,kind="本段待查 · 保留原文",text="\n".join(text),proofs=proof)


CUES=dict(definition="定义",condition="限定",revision="修正",objection="异议",note="注释",negation="否定")


def aligned(inputs,volumes,manifest,titles,query,lexicon,check):
    known={r["term"] for r in lexicon.entries.values() if r["kind"] not in ("work","person")}
    sources={}
    for ed,book in volumes.items():
        if ed in inputs[2]["books"]:
            _,view=rebuild(book,manifest[ed],inputs,check)
            sources[ed]=follow.origins(book,view,known,check)
    for ed,book in volumes.items():
        check()
        origins=[v for key,v in sources.items() if key!=ed or len(volumes)==1]
        selections,_,graph=follow.trace(origins,book,check)
        for hit in selections:
            check()
            r=hit["record"]
            meta=graph.nodes[r["origin"]]
            unit=graph.nodes[meta["unit"]]
            src=unit["edition"]
            origin=sources[src]
            word=origin.probes[meta["id"]].word
            if query and query not in word and query not in "".join(book.verify(hit["line"])):
                continue
            proofs=[]
            def attach(volume,ref,role):
                proofs.extend(pieces(volume,ref,role))
            attach(volumes[src],origin.proofs[meta["refs"][-1]],"出发依据")
            attach(volumes[src],origin.proofs[meta["refs"][0]],"出发原词")
            attach(book,hit["line"],"另处原句")
            attach(book,hit["word"],"相同写法")
            attach(book,hit["signal"],"另处提示")
            distance=dict(within="同版另页",edition="同作异版",across="不同作品")
            yield ed,dict(id=r["id"],title=titles[src]+" → "+titles[ed],proofs=proofs,
                          kind=distance[r["direction"]]+" · "+CUES[r["cue"]]+"线索",
                          text="机器拟问 · "+unit["question"]+"\n原词相同，含义、发言人、可比性和论证关系待核。")


def review_head(page,report):
    head=last(REVIEW_LOG)
    if not head or head.get("units")!=page["checkpoint"]:
        return head,None
    info=artifact(head["checkpoint"])
    ensure(info["version"]==review.VERSION and info["model"]==report["model"] and
           info["state"]==head["state"]=="diagnostic_only" and info["units"]==head["units"] and
           info["code"]==sha256(Path(review.__file__).read_bytes()).hexdigest() and
           info["books"].keys()==report["books"].keys() and info["counts"]==head["counts"],"review_changed")
    control=artifact(info["controls"])
    ensure(control["version"]==review.VERSION and control["model"]==info["model"]
           and control["state"]=="diagnostic_only" and control["counts"]==info["control_counts"],"controls_changed")
    return head,info


def comparisons(book,title,records,view,state,report,query,check):
    ed=book.source["edition"]
    item=state["books"][ed]
    ensure(item["snapshot"]==book.snapshot and item["graph"]==report["books"][ed]["graph"]
           and not item["bindings"].keys() & item["held"].keys(),"different_book")
    results=review.reopen(book,records,item["bindings"],state["model"],artifact,check)
    for record in records:
        markers=review_cues.check_words(book,record)
        bases=review_cues.direct_basis(record)
        ensure(bases.keys()<=view.notes.keys() and bases.keys()<=view.graph.nodes.keys(),"withdrawn_basis")
        readings={e["unit"]["id"]:e["unit"]["statement"] for e in record["entries"]}
        for entry in record["entries"]:
            check()
            u=entry["unit"]
            uid=u["id"]
            ensure(uid in view.notes and uid in view.graph.nodes,"withdrawn")
            proof=[]
            text=["机器拟问 · "+u["question"],"机器释义 · "+u["statement"],
                  "初拟范围 · "+(u["scope"].strip() or "未注明")]
            for other,overlap,identical in review_cues.also_used(bases,uid):
                label="相同依据" if identical else f"共用 {overlap} 处分句"
                text.append(f"同段另一释义（{label}） · {readings[other]}")
            result=results.get(uid)
            if result:
                label="整段与分句冲突，待核" if "inconsistent" in result["flags"] else result["grade"]
                text.append("模型整段判读 · "+result["grade"])
                original=[i for i,r in enumerate(result["rows"],1) if r["previous"]=="supports"]
                retained=[i for i in original if result["rows"][i-1]["role"]=="supports"]
                alternate=[i for i,r in enumerate(result["rows"],1)
                           if r["role"]=="supports" and i not in original]
                ensure(original,"missing_original_basis")
                if len(retained)!=len(original):
                    changed="原依据全部改判" if not retained else "原依据部分改判"
                    where="、".join(str(i) for i in original if i not in retained)
                    text.append(f"{changed} · 请查分句 {where}。")
                    if alternate:
                        text.append("复读另选的依据 · 分句 "+"、".join(map(str,alternate))+"。")
                    elif not retained:
                        text.append("复读没有指出直接依据。")
                text.append(f'发言身份 · {u["suggested_voice"]} → {result["suggested_voice"]}，'
                            f'语气 · {u["stance"]} → {result["stance"]}')
                if "changed_voice" in result["flags"] and not any(r["speaker"] for r in result["rows"]):
                    text.append("归属改判缺出处 · 复读没有指出发言人在哪个分句出现。")
                text.append("机器定位未通过对照。原字提示只供回看，不确认发言者、范围或语义。")
                if result["flags"]:
                    text.append("疑点 · "+"、".join(FLAGS[flag] for flag in result["flags"]))
                for n,row in enumerate(result["rows"],1):
                    use=ROLES[row["previous"]] if row["previous"] else "未选"
                    role=f'{n} · {use} → {REVIEW_ROLES[row["role"]]}'
                    proof.extend(pieces(book,row["ref"],role))
            else:
                label="输出截断" if uid in item["held"] else "待复读"
            for n,marker in enumerate(markers,1):
                place="邻句" if marker["adjacent"] else "本段"
                source=f'{n} · {place}原字 · {review_cues.LABELS[marker["kind"]]}'
                proof.extend(pieces(book,marker["ref"],source))
            for n,ref in enumerate(record["context"],1):
                proof.extend(pieces(book,ref,f"{n} · 原句与上下文"))
            if not query or query in label or any(query in s for s in text) or any(
                    query in p["role"] for p in proof) or any(
                    query in "".join(book.verify(ref)) for ref in record["context"]):
                yield dict(id=uid,title=title,kind="机器复读 · "+label,text="\n".join(text),proofs=proof)


MOVES=dict(unchecked="待复读",same="直接依据未换",added="复读补充依据",partial="原依据部分改判",
           unsupported="原依据全部改判 · 无替代依据",within="原依据全部改判 · 同句改选",
           other="原依据全部改判 · 换到另句",mixed="原依据全部改判 · 同句和另句并用")


def parallel_cards(book,title,records,view,original,reviewed,queue,query,check):
    ed=book.source["edition"]
    opinions={}
    if reviewed and ed in reviewed["books"]:
        old=reviewed["books"][ed]
        ensure(old["snapshot"]==book.snapshot and old["graph"]==original["books"][ed]["graph"]
               and not old["bindings"].keys() & old["held"].keys(),"different_book")
        opinions=review.reopen(book,records,old["bindings"],reviewed["model"],artifact,check)
    atlas=artifact(queue["atlas"])
    plan=book.plan(check,780)
    for data,refs,near in compare.passages(book,plan,atlas,queue,records,view,opinions,check):
        check()
        columns={k:str(i) for i,k in enumerate(data["clauses"],1)}
        numbers={k:str(i) for i,k in enumerate(data["proposals"],1)}
        lines=[]
        def picks(keys):
            return "、".join(columns[k] for k in keys) or "无"
        for k,n in numbers.items():
            unit=view.graph.nodes[k]
            p=data["proposals"][k]
            voice=unit["suggested_voice"]
            lines.extend([f'稿 {n} · '+unit["question"],unit["statement"],
                          "拟定范围 · "+(unit["scope"].strip() or "未注明")])
            if p["review"]:
                voice+=" → "+p["voice"]
                if "changed_voice" in p["flags"] and not p["speaker_line"]:
                    voice+="（归属改判缺出处）"
            lines.append("机器建议的发言身份 · "+voice)
            if unit["revisit"]:
                lines.append("限定待核 · 回看原句的条件、异议或例外。")
            path=MOVES[p["movement"]]+" · 初选分句 "+picks(p["before"])
            if p["after"] is not None:
                path+=" → 复读 "+picks(p["after"])
            lines.append(path)
            if "inconsistent" in p["flags"]:
                lines.append("复读整段与分句冲突，须复核。")
            for role in ("qualifies","exception","opposes","revises","illustrates"):
                before,after=([key for key,pair in zip(columns,p["roles"],strict=True) if pair[i]==role]
                              for i in (0,1))
                if before or after:
                    lines.append(REVIEW_ROLES[role]+" · "+picks(before)+
                                 (" → "+picks(after) if p["review"] else ""))
        for key,peers in data["shared"].items():
            lines.append(f'共用分句 {columns[key]} · 稿 '+"、".join(numbers[u] for u in peers)+"，须分别核对。")
        proofs=[]
        sentences={k:str(i) for i,k in enumerate(data["sentences"],1)}
        marked=set()
        def show(key,label):
            parent=data["parents"].get(key,key)
            marks=data["markers"].get(parent,[])
            if marks and parent not in marked:
                label+=" · 本句有"+"、".join(dict.fromkeys(review_cues.LABELS[tag] for tag,_ in marks))
                marked.add(parent)
            proofs.extend(pieces(book,refs[key],label))
        for i,key in near:
            if i<0:
                show(key,f"前 {-i} 句 · 语境")
        for key,n in columns.items():
            parent=data["parents"][key]
            show(key,f'原句 {sentences[parent]} · 分句 {n}')
        for i,key in near:
            if i>0:
                show(key,f"后 {i} 句 · 语境")
        if not query or any(query in s for s in lines) or any(query in p["role"] for p in proofs) or any(
                query in "".join(book.verify(refs[k])) for k in [*sentences,*(k for i,k in near)]):
            yield dict(id=data["id"],title=title,
                       kind=f"同段 {len(numbers)} 份机器稿 · 正文 {len(sentences)} 句 · 尚待核实",
                       text="\n".join(lines),proofs=proofs)


ROLE_REVIEW=digest(["role-review-2",review_cues.SELECTION_VERSION])


def review_sources(book, records, check):
    result = {}
    for record in records:
        check()
        ensure(record["id"]==digest({k:v for k,v in record.items() if k!="id"}),"invalid_record")
        refs={p["id"]:p for p in record["context"]}
        labels={p["id"]:p["label"] for p in record["coverage"]}
        ensure(set(labels)<=refs.keys() and len(labels)==len(record["coverage"]),"context_missing")
        for entry in record["entries"]:
            u=entry["unit"]
            ensure(not u["speaker_verified"] and not u["publication_eligible"] and not u["retrieval_eligible"]
                  and u["approval"]=="unreviewed" and u["voice"]=="未明" and not u.get("owner"),
                  "not_unreviewed")
            by_parent=defaultdict(list)
            for choice in entry["selected"]:
                parent=choice["parent"]
                mid=parent["id"]
                ensure(mid in labels and refs[mid]==parent,"unbound_parent")
                by_parent[mid].append(choice)
            for mid in sorted(set(by_parent) | set(u["revisit"])):
                ref=refs[mid]
                book.verify(ref)
                row=result.setdefault(mid,dict(label=labels[mid],uses={}))
                ensure(row["label"]==labels[mid] and u["id"] not in row["uses"],"duplicate_reading")
                choices=by_parent[mid]
                gaps=review_cues.selection_gaps(book,ref,[p["ref"] for p in choices])
                row["uses"][u["id"]]=dict(uses=[[p["ref"]["id"],p["role"]] for p in choices],
                                            revisit=mid in u["revisit"],gaps=gaps,
                                            missing_scope=not u["scope"].strip())
    return result


def review_cards(book, title, records, check):
    """One parent sentence per card, with separate hypotheses and clause assignments."""
    groups=review_sources(book,records,check)
    proofs={r["id"]:r for record in records for r in record["context"]}
    proposals={e["unit"]["id"]:e["unit"] for r in records for e in r["entries"]}
    refs={p["ref"]["id"]:p["ref"] for r in records for e in r["entries"] for p in e["selected"]}
    pending=[]
    for mid,row in groups.items():
        roles={role for entry in row["uses"].values() for _,role in entry["uses"]}
        revisit=any(entry["revisit"] for entry in row["uses"].values())
        contrast=row["label"] in ("限定","异议","自我修正") and roles=={"supports"}
        priority=0 if contrast else 1 if len(roles)>1 else 2 if revisit else 3
        if priority==3 and not any(entry["gaps"] for entry in row["uses"].values()):
            continue
        first=proofs[mid]["segments"][0]
        pending.append((priority,first["page_number"],first["start"],mid))
    for priority,_,_,mid in sorted(pending):
        check()
        row=groups[mid]
        reason=("初读需留意，二读仅作依据","同一句有多种用途","二读建议补查","选句外还有用语待核")[priority]
        hints={}
        lines=["初读标为“"+row["label"]+"”。下列用途均待核，请分别判断。"]
        labels={}
        for i,(uid,group) in enumerate(row["uses"].items(),1):
            unit=proposals[uid]
            parts=[]
            for ref,role in group["uses"]:
                code=labels.setdefault(ref,len(labels)+1)
                parts.append(f"分句 {code} 作{ROLES[role]}")
            usage="、".join(parts) or "建议补读，未列为依据"
            if parts and group["revisit"]:
                usage+="，需补读"
            lines.extend(["",f'{i} · {unit["question"]}',unit["statement"],
                          "范围 · "+(unit["scope"].strip() or "未写明"),
                          f'发言者待核 · 模型建议为{unit["suggested_voice"]}',usage])
            for gap in group["gaps"]:
                ref=gap["ref"]
                code=hints.setdefault(ref["id"],(len(hints)+1,ref))[0]
                where="部分在所选分句外" if gap["coverage"]=="partial" else "在所选分句外"
                lines.append(f'提示 {code} · {review_cues.LABELS[gap["kind"]]}{where}')
        if hints:
            lines.insert(1,"请结合完整原句核对提示。原词本身不能确定发言者或推翻释义。")
        names={mid:"完整原句"}
        for ref,code in labels.items():
            names[ref]=f"完整原句 · 分句 {code}" if ref==mid else f"分句 {code}"
        for ref,(code,_) in hints.items():
            names[ref]=(names[ref]+" · " if ref in names else "")+f"提示 {code}"
        evidence=[]
        for ref,label in names.items():
            proof=proofs[mid] if ref==mid else refs[ref] if ref in labels else hints[ref][1]
            evidence.extend(pieces(book,proof,label))
        yield dict(id=digest([ROLE_REVIEW,mid,row]),title=title,
                   kind=f'{reason} · {len(row["uses"])} 项释义',text="\n".join(lines),proofs=evidence)


def context_card(book,title,record,group):
    labels={"background":"仅作背景","outside":"未送入","partial":"只送入一部分","selectable":"可选原文"}
    role_names={name:k for k,name in oc.FUNCTIONS.items()}
    seen=[]
    texts=["下列内容是机器释义，发言者和适用范围待核。相邻用语是否有关，需读原文判断。"
           if record["entries"] else "本次未形成可核释义。请回到原句补读，不能据此判断原文没有价值。"]
    if record["holds"]:
        texts.append(f'有 {len(record["holds"])} 项提案未通过格式或引据检查，未列入释义。')
    for i,entry in enumerate(record["entries"],1):
        unit=entry["unit"]
        texts.append(f'{i}　{unit["question"]}　{unit["statement"]}　范围　{unit["scope"] or "待核"}')
    proofs=[]
    for line in group["lines"]:
        ref=line["ref"]
        d=line["distance"]
        start,end=line["start"],line["stop"]
        size=sum(s["end"]-s["start"] for s in ref["segments"])
        if d:
            label=("前" if d<0 else "后")+str(abs(d))+"句"
            note=(f"仅作背景，送入整句中的 [{start}, {end})，共 {size} 字" if end else "未送入本次二读")
        else:
            seen.append(ref["id"])
            label=f"原句 {len(seen)}"
            roles=[]
            for j,entry in enumerate(record["entries"],1):
                picked=[role_names[s["role"]] for s in entry["selected"] if s["parent"]["id"]==ref["id"]]
                if picked:
                    roles.append(f'{j} 作'+"/".join(dict.fromkeys(picked)))
            note="，".join(roles) or ("各项释义均未选用" if record["entries"] else "待补读")
            if roles and line["marks"] and line["unused"]:
                note+="，未选用 "+"/".join(str(group["units"].index(uid)+1) for uid in line["unused"])
        texts.append(label+"　"+note)
        proofs.extend(pieces(book,ref,label+" · "+note))
        for mark in line["marks"]:
            name=label+" · "+labels[mark["visibility"]]+" · "+reading_context.LABELS[mark["kind"]]
            proofs.extend(pieces(book,mark["ref"],name))
    kind=f'二读语境 · {len(group["units"])} 项释义' if record["entries"] else "二读未成稿 · 补查原文"
    return dict(id=group["id"],title=title,kind=kind,
                text="\n".join(texts),proofs=proofs)


def context_cards(book,title,records,view,doc,state,check,only_cut):
    atlas=artifact(doc["atlas"])
    queue=artifact(state[3]["index"][book.source["edition"]]["queue"])
    for record,rows,heading in reading_context.windows(book,atlas,queue,records,view,check):
        group=reading_context.inspect_record(book,rows,record,heading)
        if group and (not only_cut or any(
                abs(line["distance"])==1 and any(m["visibility"] in ("outside","partial") for m in line["marks"])
                for line in group["lines"])):
            yield context_card(book,title,record,group)


def reread_head(preview,state):
    head=last(BASE/reread.STATUS)
    if not head:
        return head,None
    data=artifact(head["checkpoint"])
    code=[sha256(Path(m.__file__).read_bytes()).hexdigest()
          for m in (reread,reading_context,oc,oc.cr,oc.clauses)]
    ensure(data["state"]==head["state"]=="private_comparison" and data["version"]==reread.VERSION
           and data["counts"]==head["counts"] and data["plan"]==head["plan"] and
           data["code"]==code and data["model"]==state[2]["model"] and data["shelf"]==SHELF and
           data["books"].keys()==state[2]["books"].keys() and data["preview"]==preview["checkpoint"],
           "stale_reread")
    return head,data


def reread_card(book,title,record,row,result,added,view=None):
    states={"pending":"待补读","incomplete":"生成不完整 · 需复查","compared":"已收到补读回答 · 待核"}
    changes={"kind":"类别","question":"问题","statement":"释义","suggested_voice":"发言者",
             "stance":"语气","scope":"范围","roles":"证据作用或出处"}
    comparisons={"multiple":"同处依据有多种释义，分别核查","absent_basis":"仅原稿选用这组依据",
                 "added_basis":"仅补读选用这组依据","same":"所查字段相同","changed":"有差异"}
    ensure(row["record"]==record["id"] and (result is not None)==(row["state"]=="compared")
           and row["added"]=={k:v["id"] for k,v in added.items()},"missing_comparison")
    if result is not None:
        ensure(result["id"]==row["comparison"] and result["source"]["response"]==row["response"]
               and result["source"]["original_record"]==record["id"],"different_comparison")
    lines=["补入的前后文仅供理解，不能直接选作本段依据。发言者、论断和变化原因待核。"]
    refs={}
    def attach(ref,caption):
        refs.setdefault(ref["id"],(ref,[]))[1].append(caption)
    for side,ref in added.items():
        attach(ref,side+(" · 补入部分" if result else " · 待补读部分"))
    ids={r["id"] for r in record["coverage"]}
    for i,ref in enumerate(record["context"],1):
        attach(ref,("可选原句 " if ref["id"] in ids else "完整邻句 ")+str(i))
    names={}
    for label,reading in (("原稿",record),("补读",result)):
        if reading is None:
            continue
        if not reading["entries"]:
            lines.append(label+"未形成可核释义。")
        if reading["holds"]:
            lines.append(f'{label}有 {len(reading["holds"])} 项未通过格式或引据检查。')
        if reading["check"]:
            lines.append(label+"待查　"+reading["check"])
        for i,entry in enumerate(reading["entries"],1):
            u=entry["unit"]
            name=names[u["id"]]=label+str(i)
            lines.append(f'{name}　{u["question"]}　{u["statement"]}　{u["kind"]} · '
                         f'{u["suggested_voice"]} · {u["stance"]} · 范围 {u["scope"] or "待核"}')
            for selected in entry["selected"]:
                attach(selected["ref"],name+" · "+ROLES[selected["role"]])
    if result:
        for change in result["differences"]:
            who="、".join(names[k] for k in change["before"]+change["after"])
            detail="、".join(changes[k] for k in change["fields"])
            lines.append(who+"　"+comparisons[change["state"]]+("　"+detail if detail else ""))
    links=context_backlinks.cited_elsewhere(book,view,record,added) if view else []
    if links:
        lines.append("以下为相邻段工作稿对重合原文的用法。只在各自段落中待核，不作为本段的独立证据。")
    for i,link in enumerate(links,1):
        unit=view.graph.nodes[link["unit"]]
        name=f'相邻段 {i}（{link["side"]}）'
        lines.append(f'{name}　{unit["question"]}　{unit["statement"]}　发言者待核 · 范围 {unit["scope"] or "待核"}')
        for part in link["hits"]:
            attach(part["ref"],name+" · "+ROLES[part["role"]])
            if part["ref"]!=part["overlap"]:
                attach(part["overlap"],name+" · 与补入文字重合的部分")
    proofs=[part for ref,captions in refs.values() for part in pieces(book,ref," / ".join(captions))]
    return dict(id=digest([reread.VERSION,context_backlinks.VERSION,row,links]),title=title,kind=states[row["state"]],
                text="\n".join(lines),proofs=proofs)


def retry_head(first,report):
    head=last(BASE/retry.STATUS)
    if not head or not report or head["original"]!=first["checkpoint"]:
        return head,None
    data=artifact(head["checkpoint"])
    ensure(data["version"]==retry.VERSION and data["original"]==first["checkpoint"]
           and data["state"]==head["state"]=="private_retry" and data["plan"]==head["plan"]
           and data["counts"]==head["counts"] and data["model"]==report["model"]
           and data["code"][Path(retry.__file__).name]==sha256(Path(retry.__file__).read_bytes()).hexdigest()
           and data["books"].keys()==report["books"].keys()
           and all(data["books"][ed].keys()=={k for k,v in entries.items() if v["state"]=="incomplete"}
                   for ed,entries in report["books"].items()),"stale_retry")
    return head,data


def change_card(book,title,record,original,result,added,view,query,recovered):
    first=original["state"]
    row=recovered or original
    groups=changes.excerpts(book,record,result)
    if not changes.choose(query,groups,first):
        return None
    block=reread_card(book,title,record,row,result,added,view)
    comments=[]
    if first=="incomplete":
        comments.append("首次补读未完成。"+(
            "本次仅放宽回答长度，结果与原批分开核查。" if recovered and result else
            "延长后仍未完成，保留原稿。" if recovered and row["state"]=="incomplete" else "尚无恢复结果。"))
        block["kind"]="补读恢复 · "+block["kind"]
    if result:
        comments.append("按同一处原文列出两遍中的用法。序号对应下方释义，可能在回答不同问题。")
    category=query.partition(" ")[2]
    def explain(items,prefix):
        return "、".join(f'{prefix}{p["number"]}（{ROLES[p["role"]]}）' for p in items) or prefix+"未选"
    for group in groups:
        labels=group["flags"]
        if not labels or (category not in ("","重试") and category not in labels):
            continue
        pos="、".join(f'第{s["page_number"]}页 [{s["start"]}, {s["end"]})' for s in group["ref"]["segments"])
        comments.append(pos+"　"+explain(group["before"],"原稿")+" → "+explain(group["after"],"补读")
                        +"　"+"、".join(changes.FILTERS["#补读核引 "+flag] for flag in labels))
    block["text"]="\n".join(comments+[block["text"]])
    block["id"]=digest([changes.VERSION,block["id"],query,original,groups])
    return block


def claim_head(parent,recovery):
    head=last(BASE/claims.STATUS)
    if not head or not recovery or head["parent"]!=parent["checkpoint"]:
        return head,None
    data=artifact(head["checkpoint"])
    target={ed:{k:v for k,v in rows.items() if v["state"]=="incomplete"}
            for ed,rows in recovery["books"].items()}
    ensure(data["version"]==claims.VERSION and data["parent"]==parent["checkpoint"]
           and data["state"]==head["state"]=="private_claim_check" and not recovery["counts"].get("pending")
           and data["counts"]==head["counts"] and data["model"]==recovery["model"]
           and all(data["code"][Path(m.__file__).name]==sha256(Path(m.__file__).read_bytes()).hexdigest()
                   for m in (claims,review))
           and data["plan"]==head["plan"]==digest([claims.VERSION,data["code"],data["parent"],
                                                   data["model"],target])
           and data["books"].keys()==target.keys()
           and all(data["books"][ed].keys()==rows.keys() for ed,rows in target.items()),"stale_claims")
    return head,data


def claim_cards(book,title,rows,record,first,second,bindings,view,check):
    entries=record["entries"]
    ensure(len(entries)==len(bindings) and {e["unit"]["id"] for e in entries}==bindings.keys(),
           "changed_claim_set")
    for i,entry in enumerate(entries,1):
        check()
        unit=entry["unit"]
        uid=unit["id"]
        ensure(uid in view.notes and uid in view.graph.nodes,"withdrawn")
        row=bindings[uid]
        args=(book,rows,record,entry,first,second,artifact)
        value=claims.result(*args,row)
        status={"pending":"尚未核查","incomplete":"核查回复截断","reviewed":"机器复读 · 待核"}[row["state"]]
        lines=[f'原稿 {i} / {len(entries)}　'+unit["question"],unit["statement"],
               f'初稿建议　{unit["suggested_voice"]} · {unit["stance"]} · 范围 {unit["scope"] or "待核"}']
        proofs=[]
        if value:
            lines.append(f'复读建议　{value["grade"]} · {value["suggested_voice"]} · {value["stance"]}')
            if value["flags"]:
                lines.append("待查　"+"、".join(FLAGS[k] for k in value["flags"]))
            for n,p in enumerate(value["clauses"],1):
                before=REVIEW_ROLES[p["prior"]] if p["prior"] else "未选"
                label=f'{n} · {before} → {REVIEW_ROLES[p["role"]]}'
                if p["speaker"]:
                    label+=" · 发言者线索"
                if p["scope"]:
                    label+=" · 范围线索"
                proofs.extend(pieces(book,p["ref"],label))
        else:
            lines.append("尚无有效复读判断。以下保留初稿选段与可供核查的完整正文。")
            selected={p["ref"]["id"]:p["role"] for p in entry["selected"]}
            _,_,parts=claims.prepare(*args)
            for n,(_,ref,_) in parts.items():
                role=REVIEW_ROLES[selected[ref["id"]]] if ref["id"] in selected else "未选"
                proofs.extend(pieces(book,ref,f"{n} · 初稿{role}"))
        body={v["id"] for v in record["coverage"]}
        for n,ref in enumerate(record["context"]):
            if ref["id"] not in body:
                proofs.extend(pieces(book,ref,("前文" if n==0 else "后文")+" · 仅供理解"))
        yield dict(id=digest([claims.VERSION,record["id"],uid,row]),title=title,kind=status,
                   text="\n".join(lines),proofs=proofs)


def reread_cards(book,title,records,view,doc,state,check,report,query="",extra=None,fixed=None):
    ed=book.source["edition"]
    atlas=artifact(doc["atlas"])
    queue=artifact(state[3]["index"][ed]["queue"])
    bindings=report["books"][ed]
    seen=set()
    for record,rows,_ in reading_context.windows(book,atlas,queue,records,view,check):
        request,added=reread.prepare(book,rows,record)
        if not request:
            continue
        uid=record["id"]
        ensure(uid in bindings and uid not in seen,"missing_comparison")
        seen.add(uid)
        row=bindings[uid]
        result=reread.reopen(book,rows,record,row,artifact)
        if query=="#补读核引 原稿":
            if fixed and uid in fixed["books"][ed]:
                yield from claim_cards(book,title,rows,record,row,extra["books"][ed][uid],
                                       fixed["books"][ed][uid],view,check)
            continue
        if query in changes.FILTERS:
            recovered=None
            if row["state"]=="incomplete" and extra:
                recovered=extra["books"][ed][uid]
                result=retry.reopen(book,rows,record,row,recovered,artifact)
            block=change_card(book,title,record,row,result,added,view,query,recovered)
            if block:
                yield block
        else:
            yield reread_card(book,title,record,row,result,added,view)
    ensure(seen==bindings.keys(),"changed_scope")


def open_units(user,request,check):
    user=current_operator(user)
    selected=request["editions"]
    query=request.get("query","").strip()
    added=request["mode"]=="unit_delta"
    parallel=request["mode"]=="argument_compare"
    remote=request["mode"]=="chapter_lookups"
    active=current()
    next_state=increment(active) if added or parallel or remote else None
    state=next_state or active
    context=request["mode"]=="units" and query in ("#语境","#语境 截短")
    check_claims=request["mode"]=="units" and query=="#补读核引 原稿"
    changed=check_claims or (request["mode"]=="units" and query in changes.FILTERS)
    repeat=changed or (request["mode"]=="units" and query=="#补读对照")
    by_source=request["mode"]=="units" and (context or repeat or query=="#核引")
    if by_source or remote:
        import chapter_thread_desk as chapters
        preview,inputs=chapters.current()
        ensure(inputs,"missing_review_preview")
        state=inputs[1]
    if repeat:
        repeat_head,repeated=reread_head(preview,state)
        retry_log,extra=retry_head(repeat_head,repeated) if changed else (None,None)
        claim_log,fixed=claim_head(retry_log,extra) if check_claims else (None,None)
    page,log,report,_,live=state
    manifest=read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    statuses,books=allowed(user,manifest,selected)
    show_witness=request["mode"] in ("units","unit_delta") and not by_source
    trial=witness_head(active) if show_witness else None
    links=request["mode"]=="unit_links"
    comparing=request["mode"]=="unit_reviews"
    sections=request["mode"]=="section_notes"
    personal=request["mode"]=="unit_first"
    wording=request["mode"]=="range_words"
    neighbors=request["mode"]=="range_paths"
    if wording or neighbors or remote:
        import argument_ranges_desk as ranges
        language=ranges.current()
    if personal:
        import unit_judgment
    head,reviewed=review_head(active[0],active[2]) if comparing or sections or parallel else ({},None)
    compiled=report["books"].keys() & books.keys()
    visible=books.keys() if links or wording or remote else compiled
    ensure(set(selected)<=visible,"not_compiled")
    titles={str(k):v for k,v in Work.objects.filter(pk__in=[books[e]["work"] for e in visible])
            .values_list("pk","title")}
    def summary(ed):
        item=books[ed]
        ref=dict(asset=item["asset"],rev=item["rev"],segments=[dict(page_number=1)])
        detail="可作追读目标"
        if ed in compiled:
            stat=report["books"][ed]["counts"]
            detail=f'二读 {stat["covered"]} 句 · {stat["proposals"]} 项待核'
            if added:
                old=active[2]["books"].get(ed,{}).get("counts",{})
                detail=(f'新增二读 {stat["covered"]-old.get("covered",0)} 句 · '
                        f'{stat["proposals"]-old.get("proposals",0)} 项待核')
            if comparing:
                count=len(reviewed["books"][ed]["bindings"]) if reviewed else 0
                detail=f'已复读 {count} / {stat["proposals"]} 项'
        if wording:
            detail=f'{language[1]["books"][ed]["counts"].get("wording",0)} 句有措辞线索'
        return dict(id=ed,title=titles[item["work"]],pilot=ed in compiled,info=detail,url=page_link(ref))
    shelf=sorted((summary(ed) for ed in visible),key=lambda v:(v["title"],v["id"]))
    eds=sorted(selected)
    works={books[e]["work"] for e in eds}
    if remote:
        import chapter_lookup_desk as distant
        works=set()
        lexicon=MentionIndex(vocabulary(works))
        catalog,locations=distant.catalog(next_state,last(CHECKED),lexicon)
        delta=distant.supplement(catalog,locations,preview,state,lexicon)
    else:
        lexicon=MentionIndex(vocabulary(works)) if links and works else None
    stamp=digest(["ordered-units",page["checkpoint"],log["checkpoint"],str(user.pk),head.get("checkpoint"),
                  [books[ed] for ed in eds],query,request["mode"],lexicon.fingerprint if lexicon else None])
    if wording or neighbors or remote:
        stamp=digest([stamp,language[0]["checkpoint"],ranges.paths.VERSION,ranges.roles.VERSION])
    if added or parallel:
        stamp=digest([stamp,active[0]["checkpoint"],bool(next_state)])
    if parallel:
        stamp=digest([stamp,compare.VERSION])
    if remote:
        stamp=digest([stamp,catalog.get("checkpoint"),distant.SUPPLEMENT,preview["checkpoint"],
                      distant.look.VERSION,distant.extra.VERSION])
    if by_source:
        stamp=digest([stamp,ROLE_REVIEW,preview["checkpoint"]])
    if context:
        stamp=digest([stamp,reading_context.VERSION])
    if repeat:
        stamp=digest([stamp,reread.VERSION,context_backlinks.VERSION,repeat_head])
        if changed:
            stamp=digest([stamp,changes.VERSION,retry.VERSION,retry_log])
        if check_claims:
            stamp=digest([stamp,claims.VERSION,claim_log])
    if trial:
        stamp=digest([stamp,trial[0]])
    first,skip=paging.resume(request.get("cursor"),stamp,eds)
    blocks,cursor,more=[],None,False
    matched={e:[] for e in eds}
    if (links or (remote and locations)) and compiled.intersection(eds):
        volumes={e:authorized_volume(books[e],statuses,check) for e in eds}
        names={e:titles[books[e]["work"]] for e in eds}
        pairs=(distant.cards(volumes,manifest,names,state,locations,lexicon,rebuild,query,check,language,delta) if remote else
               aligned(state,volumes,manifest,names,query,lexicon,check))
        for ed,pair in pairs:
            matched[ed].append(pair)
    for ed in eds[first:]:
        check()
        if comparing and not reviewed:
            break
        if links or remote:
            candidates=matched[ed]
        else:
            book=authorized_volume(books[ed],statuses,check)
            title=titles[books[ed]["work"]]
            if not wording:
                records,view=rebuild(book,manifest[ed],state,check)
            if repeat:
                candidates=(reread_cards(book,title,records,view,manifest[ed],state,check,repeated,
                                         query,extra,fixed) if repeated else ())
            elif context:
                candidates=context_cards(book,title,records,view,manifest[ed],state,check,query=="#语境 截短")
            elif by_source:
                candidates=review_cards(book,title,records,check)
            elif added:
                prior={r[-1] for r in active[2]["books"].get(ed,{}).get("bindings",())}
                fresh=[r for r in records if r["id"] not in prior]
                candidates=browse(book,title,fresh,view,query,check,trial,"added")
            elif wording or neighbors:
                inputs=ranges.sources(book,manifest,language)
                if wording:
                    candidates=ranges.words(book,title,inputs,query,check)
                else:
                    queue=artifact(state[3]["index"][ed]["queue"])
                    candidates=ranges.neighbors(book,title,inputs,queue,records,view,query,check)
            elif parallel:
                queue=artifact(state[3]["index"][ed]["queue"])
                candidates=parallel_cards(book,title,records,view,active[2],reviewed,queue,query,check)
            elif sections:
                from section_notebook_desk import pages
                queue=artifact(state[3]["index"][ed]["queue"])
                candidates=pages(book,title,queue,records,view,report,reviewed,query,check)
            elif personal:
                candidates=unit_judgment.first(BASE,user.pk,book,title,records,view,query,check)
            elif comparing:
                candidates=comparisons(book,title,records,view,reviewed,report,query,check)
            else:
                candidates=browse(book,title,records,view,query,check,trial)
        span=0
        for i,entry in enumerate(candidates):
            span+=1
            if i<skip:
                continue
            if len(blocks)>=(1 if personal or neighbors or parallel else LIMIT):
                more=True
                break
            blocks.append(entry)
            cursor=paging.cursor(stamp,ed,i)
        ensure(skip<=span,"moved")
        if more:
            break
        skip=0
    check(True)
    ensure((not lexicon or MentionIndex(vocabulary(works)).fingerprint==lexicon.fingerprint) and
           (not (wording or neighbors or remote) or ranges.current()[0]==language[0]) and
           (not (comparing or sections or parallel) or last(REVIEW_LOG)==head) and
           allowed(current_operator(user),manifest,selected)==(statuses,books) and
           current()[:2]==active[:2] and (not (added or parallel or remote) or increment(active)==next_state) and
           (not remote or distant.catalog(next_state,last(CHECKED),lexicon)==(catalog,locations)) and
           (not show_witness or witness_head(active)==trial),"access_changed")
    msg="选一版或两版。仅查目前二读的片段。可输入范围待核、限定待核或单句补读。#核引 比较同句释义，#语境 查二读输入，#语境 截短 查相邻句未完整送入的提示，#补读对照 比较补齐邻句前后。"
    if eds:
        msg=f"本批 {len(blocks)} 组。只查已完成二读的区间，未编纂的原文仍可全文检索。"
        if more:
            msg+="还有下一批。"
    if by_source or remote:
        after,ready=chapters.current()
        ensure(ready and after==preview,"changed_review_preview")
    if repeat:
        ensure(last(BASE/reread.STATUS)==repeat_head,"changed_comparison")
        msg=("本批尚无补读计划。" if not repeated else
             "按同一组直接引据比较，未裁决哪份解释更好。"
             +("选一版或两版。" if not eds else "还有下一批。" if more else "当前没有截短的邻句。" if not blocks else ""))
        if changed:
            ensure(last(BASE/retry.STATUS)==retry_log,"changed_retry")
            msg=("尚无补读计划。" if not repeated else
                 "只比较同一处原文。差异供核查，不能据此断定谁的解释更准确。"
                 +("选一版或两版。" if not eds else "还有下一批。" if more else "当前筛选无匹配项。" if not blocks else ""))
        if check_claims:
            ensure(last(BASE/claims.STATUS)==claim_log,"changed_claims")
            msg=("尚无与当前补读记录对应的逐条核查计划。" if not fixed else
                 "仅查两次补读截断段落的既有释义。箭头从初稿指向机器复读。仍需核对原意、归属与遗漏。"
                 +("选一版或两版。" if not eds else "还有下一批。" if more else "所选范围无待核原稿。" if not blocks else ""))
    elif context:
        msg=("每组对应一次二读输入。字符从整句开头的 0 起算，右端不计。仅提示用语，不能据此判定漏读。"
             +("选一版或两版。" if not eds else "还有下一批。" if more else "当前没有待核项。" if not blocks else ""))
    elif by_source:
        msg=("一条原句只列一次。先看初读标为限定、异议或自我修正，二读仅作依据的原句。"
             "同一句可有多种作用，未作学术裁决。"
             +("选一版或两版。" if not eds else "还有下一批。" if more else "当前没有待核项。" if not blocks else ""))
    if added:
        msg=("暂无已核过出处的新增稿。" if next_state is None else
             "只列本批新增的机器工作稿和待补读材料。原文位置已核，发言者、释义和适用范围仍待审。"
             +("请选择一至两版。" if not eds else "还有下一批。" if more else
               "所选范围和筛选条件下没有新增材料。" if not blocks else ""))
    if comparing:
        msg="当前工作稿还没有匹配的复读记录。"
        if reviewed:
            c=reviewed["control_counts"]
            msg=(f'同一模型两次判断，箭头从提取指向复读。人工未核。合成对照全项符合 {c["exact"]} / {c["expected"]}，'
                 f'发言位置 {c["speaker"]} / {c["speaker_n"]}，范围位置 {c["scope"]} / {c["scope_n"]}。'
                 +"不能据此确认、排除或调整排序。"+("还有下一批。" if more else ""))
    if parallel:
        msg=("同段只列一次原文。编号仅在本段有效，箭头从初选指向复读。前后句仅供查证。"
             +("未找到对应复读，暂列初选。" if not reviewed else "")
             +("选一至两版。" if not eds else "当前范围无匹配。" if not blocks else "还有下一段。" if more else ""))
    if personal:
        msg="只显示待查释义和原文。可跳过。初评仅保存在本机个人记录中，提交后保留首次判断。"
        if "decision" in request:
            unit_judgment.save(BASE,blocks,request["decision"],stamp)
            return open_units(user,{k:v for k,v in request.items() if k!="decision"},check)
    if links:
        msg=("请选一版有二读记录的书。加选另一版可跨书查原词。" if not compiled.intersection(eds)
             else f"本批 {len(blocks)} 处。仅列同一写法且有定义、限定等提示的候选，每词每类选一处。"
             +("还有下一批。" if more else "未列出不能证明没有其他用法。"))
    if remote:
        msg=("本次核读稿尚无匹配的远处追读记录。" if not locations else
             "请选一版有二读稿的书。选一版查本书，选两版只查两版之间。" if not compiled.intersection(eds)
             else ("仅查所选两版之间。" if len(eds)>1 else "只查本书其他目录区间或本区间十句之外。")
             +f"本批 {len(blocks)} 组。#同分句 要求另处提示与原词在同一分句。#近读 还要求词表收录或两端均有提示。可加 #新增 只查新增稿。"
             +("还有下一批。" if more else "未列出不能证明没有其他相关原文。"))
    if sections:
        msg=("仅列逐句完成二读的连续区间，目录和判断均待核。"
             +("请选择一至两版。" if not eds else "本次没有符合范围和筛选条件的稿件。" if not blocks
               else "同一句可有不同解释。稿号仅在本区间内有效。"+("还有下一批。" if more else "")))
    if wording or neighbors:
        tip=("按原书顺序列出措辞，没标出并不代表没有限定。" if wording else
             "按原句归组，从二读片段向前后各查至多十句。到目录分界或原文中断处停止。")
        msg=(f"本批 {len(blocks)} 处。" if eds else "选一版或两版。")+tip+("还有下一批。" if more else "")
    return dict(shelf=shelf,stamp=stamp,blocks=blocks,hits=[],message=msg,cursor=cursor if more else None)
