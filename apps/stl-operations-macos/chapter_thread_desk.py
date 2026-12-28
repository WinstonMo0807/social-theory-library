"""Private chapter dossiers inside the existing native research desk."""
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import re

from catalog.models import Work
from catalog.services.academic_reading import authorized_volume, digest, ensure
from catalog.services.academic_links import MentionIndex, vocabulary
from catalog.services.academic_wiki import page_link
from catalog.services.retrieval import chapter_threads as ct, report_book as paging
from blind_review import BASE, last
from chapter_catalog import MANIFEST, read, allowed, current_operator
from context_desk import artifact
from continuous_desk import pieces
from ordered_desk import SHELF
import ordered_units_desk as ui
import chapter_passage_desk as extra

LOG=BASE/"chapter-threads.status.jsonl"


def current():
    head=last(LOG)
    live=ui.increment(ui.current())
    if not head or not live:
        return head,None
    receipt=artifact(head["checkpoint"])
    spec=receipt["inputs"]
    expected=[sha256(Path(m.__file__).read_bytes()).hexdigest()
              for m in (ct,ct.look,ct.look.literal,ct.look.cues,ct.ar,ct.rq.sequence)]
    ensure(head["state"]==receipt["state"]=="private_preview" and head["counts"]==receipt["counts"]
           and spec["shelf"]==SHELF and receipt["books"].keys()==live[3]["index"].keys(),"wrong_ledger")
    words=MentionIndex(vocabulary(set()))
    if (spec["code"]!=expected or spec["protocol"]!=ct.VERSION or words.fingerprint!=spec["lexicon"]
            or spec["previous"]!=live[0]["checkpoint"] or spec["latest"]!=live[1]["checkpoint"]):
        return head,None
    preview=artifact(spec["preview"])
    ensure(preview["reading"]==spec["latest"] and
           all(preview[k]==live[2][k] for k in ("shelf","model","state","code")),"wrong_preview")
    for ed,entry in live[2]["books"].items():
        extra=preview["books"][ed]
        ensure(extra["snapshot"]==entry["snapshot"] and
               set(map(tuple,entry["bindings"]))<=set(map(tuple,extra["bindings"])),"lost_record")
    return head,(receipt,(live[0],live[1],preview,live[3],live[4]),words)


def section(book, name, t, query, check):
    group,rows,stats=t.group,t.rows,t.counts
    tag=f'#{group["root"]+1}'
    heading=t.proofs[rows[0]["heading"]]
    label="".join(book.verify(heading)).strip()
    def text(key):
        return "".join(book.verify(t.proofs[key]))
    def proof(key,title):
        return list(pieces(book,t.proofs[key],title))
    def where(i):
        r=rows[i]
        return f'区间 {r["run"]+1} 第 {r["ordinal"]+1} 句'
    desc=(f'{stats["sections"]} 个目录区间，初读 {stats["lines"]} 句，二读 {stats["second"]} 句。'
          f'还有 {stats["missing"]} 句待二读，{stats["revisit"]} 句待补读或原文异常。\n'
          f'原文含问号 {stats["questions"]} 句，初读标为问题 {stats["initial_questions"]} 句。'
          f'机器稿 {stats["drafts"]} 项，跨节追读 {stats["paths"]} 条。\n'
          f'输入 {tag} 可从头连读，输入 {tag} 跨节 可查本章线索。目录、发言和论证均待核。')
    m=re.fullmatch(r"#([0-9]+)(?:\s+(.*))?",query)
    if m and m[1]!=tag[1:]:
        return
    if not query or query=="章目" or not m and query in label:
        yield dict(id=t.seal,title=name,kind=tag+" · "+label,text=desc,proofs=proof(rows[0]["heading"],"章题"))
        if not query or query=="章目":
            return
    expr=(m[2] or "") if m else query
    targets=defaultdict(list)
    for link in t.links():
        targets[link["source_index"]].append(link)
    for i,r in enumerate(rows):
        if i%24==0:
            check()
        title=tag+" · "+text(r["heading"]).strip()
        kinds=[where(i),r["second"],"初读标作"+r["label"]]
        if r["literal_question"]:
            kinds.append("原文含问号")
        if r["alert"]:
            kinds.append("需核语境")
        if r["body_start"]:
            kinds.append("含标题")
        notes=[]
        marks=[]
        used=set()
        for uid,role,key in r["uses"]:
            claim=t.graph.nodes[uid]
            if uid not in used:
                used.add(uid)
                notes.extend(["机器拟问 · "+claim["question"],"待核释义 · "+claim["statement"],
                              "拟定范围 · "+(claim["scope"] or "未明")])
            marks.append((key,f"摘录 {len(marks)+1} · "+ui.ROLES[role]))
        for family,key,_ in r["frames"]:
            kinds.append(ct.ar.LABELS[family])
            marks.append((key,f"措辞 {len(marks)+1} · "+ct.ar.LABELS[family]))
        if targets[i]:
            notes.append(f"有 {len(targets[i])} 条跨节追读线索。")
        if (not expr or expr=="连读" or expr!="跨节" and
                any(expr in s for s in [*kinds,*notes,text(r["original"])])):
            refs=proof(r["original"],"顺读原句")
            for key,why in marks:
                refs.extend(proof(key,why))
            yield dict(id=r["id"],title=title,kind=" · ".join(kinds),
                       text="\n".join(notes+["问题、发言与论断作用需分别核实。"]),proofs=refs)
        if not expr or expr=="连读":
            continue
        for link in targets[i]:
            j=link["target_index"]
            other=rows[j]
            note=link["proposal"]
            if note:
                unit=t.graph.nodes[note]
                reason=["机器拟问 · "+unit["question"],"待核释义 · "+unit["statement"],
                        "拟定范围 · "+(unit["scope"] or "未明")]
            else:
                reason=["原文含问号" if r["literal_question"] else "初读标作问题"]
            reason.append(where(i)+" → "+where(j)+" · 另处初读标作"+other["label"])
            if other["alert"]:
                reason.append("另处有发言或论证提示，需核语境。")
            if expr!="跨节" and not any(expr in s for s in
                    [*reason,text(r["original"]),text(other["original"])]):
                continue
            refs=[]
            for k,side in ((i,"出发"),(j,"另处")):
                refs.extend(proof(rows[k]["heading"],side+"目录"))
                for line in t.around(k):
                    why="原句" if line["id"]==rows[k]["id"] else "前句" if line["ordinal"]<rows[k]["ordinal"] else "后句"
                    refs.extend(proof(line["original"],side+why))
            if note:
                refs.extend(proof(link["basis"],"初选依据"))
            refs.extend(proof(link["word"],"出发原词"))
            refs.extend(proof(link["other"],"另处原词"))
            reason.append("只核对了相同写法。请查阅两个区间的原句，另处可能无关，也可能改变理解。")
            yield dict(id=link["id"],title=title,kind="跨节追读 · "+("回查前文" if j<i else "追查后文"),
                       text="\n".join(reason),proofs=refs)


def render(book, manifest, name, entry, inputs, query, check, supplement=None):
    report,live,words=inputs
    ed=book.source["edition"]
    queue=artifact(live[3]["index"][ed]["queue"])
    atlas=artifact(queue["atlas"])
    ledger=artifact(live[4]["books"][ed])
    ensure(entry["snapshot"]==book.snapshot and manifest[ed]["atlas"]==queue["atlas"],"changed_version")
    records=[]
    if ed in live[2]["books"]:
        records,_=ui.rebuild(book,manifest[ed],live,check)
    plan=book.plan(check,780)
    for root in sorted(map(int,entry["groups"])):
        check()
        found=re.fullmatch(r"#([0-9]+)(?:\s+.*)?",query)
        if found and found[1]!=str(root+1):
            continue
        t=ct.assemble(book,plan,atlas,queue,ledger,root,records,artifact,words,check)
        ensure(t and entry["groups"][str(root)]==dict(group=t.group["id"],seal=t.seal,counts=t.counts),
               "different_chapter")
        command=extra.COMMAND.fullmatch(query)
        if command:
            yield from extra.cards(book,name,t,atlas,words,root,supplement,command,check)
        else:
            yield from section(book,name,t,query,check)


def open_chapters(user, request, check):
    staff=current_operator(user)
    selected=sorted(request["editions"])
    query=request.get("query","").strip()
    manifest=read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    access,books=allowed(staff,manifest,selected)
    head,inputs=current()
    command=extra.COMMAND.fullmatch(query)
    if command and command[2]:
        ensure(command[1] and len(selected)==1,"choose_one_chapter")
    supplement=extra.current(head,inputs) if command else None
    entries={}
    if inputs:
        for ed,handle in inputs[0]["books"].items():
            if ed in books:
                check()
                entry=artifact(*handle)
                if entry["groups"]:
                    entries[ed]=entry
    ensure(set(selected)<=entries.keys(),"unavailable")
    names={str(k):v for k,v in Work.objects.filter(pk__in=[books[e]["work"] for e in entries])
           .values_list("pk","title")}
    def title(e):
        return names[books[e]["work"]]
    shelf=[dict(id=e,title=title(e),pilot=True,
                info=f'{len(v["groups"])} 个章级分组 · 二读 {v["counts"]["second"]} / {v["counts"]["lines"]} 句',
                url=page_link(dict(asset=books[e]["asset"],rev=books[e]["rev"],segments=[dict(page_number=1)])))
           for e,v in sorted(entries.items(),key=lambda p:(title(p[0]),p[0]))]
    stamp=digest([ct.VERSION,head,str(staff.pk),[books[e] for e in selected],query])
    if command:
        stamp=digest([stamp,supplement[0] if supplement else None])
    first,skip=paging.resume(request.get("cursor"),stamp,selected)
    blocks,cursor,more=[],None,False
    for ed in selected[first:]:
        book=authorized_volume(books[ed],access,check)
        records=render(book,manifest,title(ed),entries[ed],inputs,query,check,supplement)
        span=0
        for i,block in enumerate(records):
            span+=1
            if i<skip:
                continue
            if len(blocks)>=6:
                more=True
                break
            blocks.append(block)
            cursor=paging.cursor(stamp,ed,i)
        ensure(skip<=span,"moved")
        if more:
            break
        skip=0
    check(True)
    final,ok=current()
    ensure(final==head and bool(ok)==bool(inputs) and
           allowed(current_operator(user),manifest,selected)==(access,books),"scope_changed")
    if command:
        ensure(extra.current(final,ok)==supplement,"changed_passages")
        ensure(not command[3] or blocks,"expired_card")
    message=("尚无匹配的整章连读核验记录。" if not inputs else
             "只列有完整初读、已定位章题且无已知缺页的目录组。输入章目中的编号连读，输入跨节查其他小节。"
             +("还有下一批。" if more else "所选范围没有相符内容。" if selected and not blocks else ""))
    if command:
        message=("当前没有与原文、章节和索引版本相符的补查记录。" if not supplement else
                 "仅供核对的跨节向量线索，按原页排列。可直接查看出处，或只选一版输入卡片编号。"
                 +("还有下一批。" if more else "所选范围没有补查结果。" if selected and not blocks else ""))
    return dict(shelf=shelf,stamp=stamp,blocks=blocks,hits=[],message=message,cursor=cursor if more else None)
