"""Display signed original fragments and context. Only available to the existing curator."""
from hashlib import sha256
from pathlib import Path

from catalog.services.academic_reading import ensure
from catalog.services.retrieval import argument_paths as paths, argument_roles as roles
from blind_review import BASE,last
from context_desk import artifact
from continuous_desk import pieces
from ordered_desk import SHELF
import voice_scope_desk as speech

ar=paths.spans
LOG=BASE/"argument-ranges.status.jsonl"
OVERLAP=dict(inside="摘录位于所述内容内",includes="摘录涵盖所述内容",
             partial="摘录与所述内容部分重合",elsewhere="摘录在所述内容之外")


def current():
    page=last(LOG)
    ensure(page and page["state"]=="private_locations","no_range_table")
    report=artifact(page["checkpoint"])
    index,forms,_=speech.load()
    ensure(report["state"]==page["state"] and report["shelf"]==SHELF and report["voice"]==speech.CATALOG
           and report["code"]==[sha256(Path(ar.__file__).read_bytes()).hexdigest(),*index["code"]]
           and report["books"].keys()==index["books"].keys() and report["lexicon"]==forms.lexicon
           and report["counts"]==page["counts"],"changed_table")
    return page,report,index,forms


def sources(book,manifest,state):
    _,report,index,forms=state
    atlas,turns=speech.sources(book,manifest,index,forms)
    entry=report["books"][book.source["edition"]]
    table=artifact(*entry["table"])
    ensure(entry["snapshot"]==book.snapshot and table["counts"]==entry["counts"],"wrong_volume")
    ar.verify(book,atlas,turns,forms,table)
    return atlas,turns,forms,table


def details(book,ref,frames,turns):
    marks=[]
    text=[]
    proofs=list(pieces(book,ref,"线索原句"))
    for i,(node,parts) in enumerate(frames,1):
        marks.append(ar.LABELS[node["family"]])
        for k,p in parts.items():
            proofs.extend(pieces(book,p,f"措辞 {i} · "+ar.FIELDS[k]))
        flags=set(node["flags"])
        if "prior_negation" in flags:
            text.append("前面另有否定，须核对否定的对象。")
        if flags-{"prior_negation"}:
            text.append("需回看原页核对句界、引号和范围。")
    for i,(turn,parts) in enumerate(turns,1):
        marks.append(speech.MODES[turn["mode"]])
        text.append(speech.summarize(turn))
        for k,p in parts.items():
            proofs.extend(pieces(book,p,f"发言 {i} · "+speech.ROLES[k]))
    return "、".join(dict.fromkeys(marks)),list(dict.fromkeys(text)),proofs


def words(book,title,inputs,query,check):
    atlas,turns,forms,table=inputs
    for row in table["rows"]:
        check()
        if not row[6]:
            continue
        ref,frames,speakers=ar.resolve(book,atlas,turns,forms,row)
        labels,text,proofs=details(book,ref,frames,speakers)
        local=roles.project(book,ref,frames,speakers,atlas["runs"][row[0]].get("title"))
        if local.holds:
            text.append("存在未能判明的范围或发言，需核原页。")
        for edge in local.edges():
            a,b,why=roles.LABELS[edge["predicate"]]
            text.append(f"句内候选 · {a} → {b}。"+why)
        if query and query not in labels and query not in "".join(book.verify(ref)) and not any(
                query in v for v in text):
            continue
        text.insert(0,"这里只标出原文措辞。适用对象、条件和发言人均待核。")
        yield dict(id=ref["id"],title=title,kind=labels,text="\n".join(text),proofs=proofs)


def neighbors(book,title,inputs,queue,records,view,query,check):
    """Read a shared sentence once. Keep each proposal, basis, distance and scope independent."""
    atlas,turns,forms,table=inputs
    plan=book.plan(check,780)
    groups={}
    for item in paths.find(book,plan,atlas,queue,turns,forms,table,records,view,check,radius=10):
        node=item.node
        delta=node["distance"]
        where="本段" if not delta else ("前文" if delta<0 else "后文")+f" · 距本段 {abs(delta)} 句"
        words=[item.source["question"],item.source["statement"],where]
        words.extend(ar.LABELS[f["family"]] for f,_ in item.frames)
        words.extend(speech.MODES[t["mode"]] for t,_ in item.turns)
        if node["shared"]:
            words.append("同一写法")
        if query and not any(query in v for v in words) and not any(
                query in "".join(book.verify(item.points[k])) for k in node["bridge"]):
            continue
        groups.setdefault((node["run"],node["ordinal"]),[]).append((where,item))
    for pos in sorted(groups):
        group=groups[pos]
        first=group[0][1]
        labels,text,proofs=details(book,first.row,first.frames,first.turns)
        text.insert(0,"相邻原句不一定谈论同一对象。逐项核对，不能将不同解释合为一次判断。")
        if first.node["discourse_pointer"]:
            text.append("句首可能承接前文，请核指代。")
        refs={}
        contexts={}
        for i,(where,item) in enumerate(group,1):
            check()
            node=item.node
            ensure(item.row==first.row,"mixed_sentence")
            text.extend([f"稿 {i} · {where}","机器拟问 · "+item.source["question"],
                         "待核释义 · "+item.source["statement"]])
            def cite(proof,kind):
                key=kind,proof["id"]
                if key not in refs:
                    refs[key]=(proof,kind+" "+str(len(refs)+1))
                return refs[key][1]
            links=[cite(ev["ref"],"依据") for ev in item.source["evidence"] if ev["role"]=="supports"]
            ensure(links,"no_support")
            text.append("、".join(links))
            if node["shared"]:
                a=cite(item.points[node["shared"]["from_word"]],"出发原词")
                b=cite(item.points[node["shared"]["other_word"]],"相同写法")
                text.append(f"{a} 和{b} 可见同一写法，含义是否相同待核。")
            for values in node["relation_to_words"].values():
                for ref,k in values:
                    text.append(cite(item.points[ref],"所选摘录")+" · "+OVERLAP[k]+"。")
            for k in node["bridge"]:
                if k!=node["target"]:
                    contexts[k]=item.points[k]
        for proof,label in refs.values():
            proofs.extend(pieces(book,proof,label))
        def location(proof):
            part=proof["segments"][0]
            return part["page_number"],part["start"]
        for i,ref in enumerate(sorted(contexts.values(),key=location),1):
            side="上文" if location(ref)<location(first.row) else "下文"
            proofs.extend(pieces(book,ref,f"顺读 {i} · {side}"))
        yield dict(id=first.row["id"],title=title,kind=labels+f" · 涉及 {len(group)} 项",
                   text="\n".join(text),proofs=proofs)
