"""Render private, revision-bound reading leads only for the explicitly requested volumes."""
from collections import Counter
from hashlib import sha256
from pathlib import Path

from catalog.services.academic_reading import digest,ensure
from catalog.services.retrieval import chapter_lookups as look,chapter_supplement as extra
from blind_review import BASE,last
from context_desk import artifact
from continuous_desk import pieces
from ordered_desk import SHELF
import argument_ranges_desk as ranges

LOG=BASE/"chapter-lookups.status.jsonl"
SUPPLEMENT="ba40ac5c34c93b345762d5e44aac9704083808de5dd57943e73f7c17567538ac"
PLACES=dict(earlier="同区间前文",later="同区间后文",section="同章其他区间",chapter="同书另一章",
            separate="其他目录区间",edition="同作品另一版",across="跨书")
CUES=dict(definition="定义",condition="条件",revision="修正",objection="异议",note="注释",
          reported="转述",speaker="发言",method="方法",negation="否定")


def distribute(book,groups):
    """Offer a first example per spelling before repeating one, within this authorized direction."""
    ordered=[]
    totals=Counter()
    for group in groups:
        word="".join(book.verify(group[0][1]["other"]))
        rank=(min(list(CUES).index(n["cue"]) for n,_ in group),not group[0][0]["listed"],-len(word))
        ordered.append((rank,word,group))
        totals[word]+=1
    turns=Counter()
    order=[]
    for rank,word,group in sorted(ordered,key=lambda item:item[0]):
        turns[word]+=1
        order.append((turns[word],totals[word],group))
    return sorted(order,key=lambda item:item[0])


def catalog(state,checked,lexicon):
    head=last(LOG)
    if not head or not state:
        return head,None
    report=artifact(head["checkpoint"])
    spec=report["inputs"]
    expected=[sha256(Path(m.__file__).read_bytes()).hexdigest() for m in
              (look,look.literal,look.literal.oc,look.rq,look.rq.sequence,look.rq.cr,look.cues)]
    ensure(report["state"]==head["state"]=="private_locations" and head["counts"]==report["counts"]
           and spec["shelf"]==SHELF and report["books"].keys()==state[3]["index"].keys(),"changed_table")
    if (spec["candidate"]!=state[0]["checkpoint"] or spec["audit"]!=checked.get("audit")
            or spec["code"]!=expected or spec["protocol"]!=look.VERSION or spec["lexicon"]!=lexicon.fingerprint):
        return head,None
    return head,report


def describe(positions,line,word,label,lines,proofs):
    reading=positions.read(line)
    matches=reading.roles(positions.book,word)
    if not matches:
        if "heading" in reading.holds:
            lines.append(label+" · 原句与标题混排，需先核页。")
        elif "unmapped" in reading.holds:
            lines.append(label+" · 缺标题位置，暂不判断原词作用。")
        elif reading.holds & {"voice","voice_boundary","split_voice"}:
            lines.append(label+" · 发言范围待核，不能将这处写法归给句中人物。")
        else:
            lines.append(label+" · 尚未确定原词在句内的作用。")
        return
    view=positions.notebook([reading])
    for edge,side,part,other in matches:
        ensure(edge["id"] in view.notes,"missing_note")
        roles=ranges.roles.LABELS[edge["predicate"]]
        lines.append(label+" · 原词位于待核的"+roles[side]+"。"+roles[2])
        for ix,p in ((side,part),(1-side,other)):
            proofs.extend(pieces(positions.book,p,label+" · "+roles[ix]))


def supplement(base,report,preview,state,lexicon):
    delta=artifact(SUPPLEMENT)
    spec=delta["inputs"]
    ensure(report and delta["state"]=="private_locations" and spec["base"]==base["checkpoint"]
           and spec["preview"]==preview["checkpoint"] and spec["lexicon"]==lexicon.fingerprint
           and spec["protocol"]==look.VERSION and delta["books"].keys()==report["books"].keys()
           and delta["counts"]["lines"]==report["counts"]["lines"]
           and delta["counts"]["proposals"]==len(set(spec["units"]))==len(spec["units"])
           and report["counts"]["proposals"]+len(spec["units"])==state[2]["counts"]["proposals"],
           "rebuild_required")
    return delta


def cards(volumes,manifest,names,state,report,lexicon,rebuild,query,check,language,delta=None):
    if not report:
        return
    new=set(delta["inputs"]["units"]) if delta else set()
    only_new,level,query=extra.filters(query) if delta else (False,"all",query)
    origins={}
    scopes={}
    positions={}
    for ed,book in volumes.items():
        queue=artifact(state[3]["index"][ed]["queue"])
        atlas=artifact(queue["atlas"])
        inputs=ranges.sources(book,manifest,language)
        ensure(inputs[0]==atlas,"changed_chapters")
        positions[ed]=ranges.roles.Positions(book,*inputs)
        scopes[ed]=atlas,queue
        if ed in state[2]["books"]:
            records,view=rebuild(book,manifest[ed],state,check)
            origins[ed]=list(look.origins(book,atlas,queue,records,view))
    for dest,book in volumes.items():
        selected=[s for ed,items in origins.items() if len(volumes)==1 or ed!=dest for s in items]
        if not selected:
            continue
        check()
        entry=report["books"][dest]
        ensure(entry["snapshot"]==book.snapshot,"different_revision")
        table=artifact(*entry["table"])["table"]
        if delta:
            addition=artifact(*delta["books"][dest])["table"]
            table=extra.combine(table,addition,delta["inputs"]["units"])
        atlas,queue=scopes[dest]
        index=look.Index(selected,lexicon.entries.values())
        matches=list(look.rebound(book,book.plan(check,780),atlas,queue,index,table,check))
        net=extra.graph(index,book,matches)
        groups={}
        for node,refs in matches:
            ensure(node["id"] in net.nodes,"lost_dependency")
            if not only_new or node["origin"] in new:
                groups.setdefault((node["origin"],node["target"]),[]).append((node,refs))
        details={}
        for key,group in list(groups.items()):
            check()
            details[key]=extra.neighborhood(index.origins[key[0]],book,group)
            if not extra.include(level,details[key]):
                del groups[key]
        for occurrence,total,group in distribute(book,groups.values()):
            check()
            node,refs=group[0]
            src=index.origins[node["origin"]]
            start=src.unit["edition"]
            labels=[CUES[n["cue"]] for n,_ in group]
            where=PLACES[node["direction"]]
            kind=where+" · "+"、".join(labels)+"用语 · 待核"
            title=names[start] if start==dest else names[start]+" → "+names[dest]
            lines=["机器拟问 · "+src.unit["question"],"原稿释义 · "+src.unit["statement"],
                   "原稿范围 · "+(src.unit["scope"].strip() or "未注明"),
                   ("词表收录此写法。具体义项待核。" if node["listed"] else "两处有相同写法。"),
                   "请分别核对两处的发言人和论述范围。文字相同不足以确定引用、赞同、反驳或思想承继。"]
            if node["origin"] in new:
                lines.append("本次新增的是出发稿。两处原文的学术关系尚待判断。")
            if total>1:
                lines.append(f"同一写法在此追读方向有 {total} 组候选，当前为第 {occurrence} 组。")
            if node["flags"]:
                lines.append("目录、句界或跨页衔接仍需核对原页。")
            proofs=[]
            for key,label in (("parent","出发原句"),("basis","初选依据"),("word","出发原词")):
                proofs.extend(pieces(src.book,refs[key],label))
            for key,label in (("before","另处前句"),("line","另处原句"),("after","另处后句"),("other","相同写法")):
                if key in refs:
                    proofs.extend(pieces(book,refs[key],label))
            for n,points in group:
                proofs.extend(pieces(book,points["signal"],"原字提示 · "+CUES[n["cue"]]))
            if look.body_start(src.book,refs["basis"],src.title):
                lines.append("出发 · 初选依据与标题有重叠。先核正文起点，暂不判断原词作用。")
            elif not src.title:
                lines.append("出发 · 缺标题位置，需先核正文起点。")
            else:
                describe(positions[start],refs["parent"],refs["word"],"出发",lines,proofs)
            describe(positions[dest],refs["line"],refs["other"],"另处",lines,proofs)
            # Keep the original broad matches. Distinguish a clue separated by punctuation
            # from the very same clue next to the word. Never assert either applies to it.
            near,matched,close=details[node["origin"],node["target"]]
            if close:
                lines.append("近读 · 另处同分句内有提示，且"+("词表收录该写法。" if node["listed"] else "出发处也有同分句提示。"))
            for k,v in near.items():
                proofs.extend(pieces(src.book,v,"出发同分句提示 · "+CUES[k]))
            if near:
                lines.append("出发 · 与原词同分句的提示有"+"、".join(CUES[k] for k in near)+"。")
            same=[CUES[k] for k in matched]
            if same:
                lines.append("另处 · 与原词同分句的提示有"+"、".join(same)+"。")
            if len(same)<len(group):
                lines.append("另处 · 部分原字提示未在原词所在分句内复现。")
            if same and near:
                lines.append("两端都有近处提示。仅按标点划分，是否限定或回应同一判断仍待核。")
            if query and not any(query in s for s in [kind,*lines]) and not any(
                    query in "".join((src.book if k in ("basis","parent","word") else book).verify(ref))
                    for k,ref in refs.items()):
                continue
            yield dest,dict(id=digest([n["id"] for n,_ in group]),title=title,kind=kind,
                            text="\n".join(lines),proofs=proofs)
