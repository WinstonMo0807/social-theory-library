"""Read the second pass in source order, including lines omitted from machine drafts.

Input is a live, permission-checked EditionReview narrowed by the layout and title
checks. Page breaks are for display only. Each draft retains all its own anchors.
"""
from collections import Counter, defaultdict

from ..academic_reading import digest, ensure
from . import reading_register as register
from .reading_alternatives import _Comparison

VERSION = "chapter-sequence-review-1"


def segments(rows, disputed):
    """No context borrowed across a missing answer, change of run or textless page."""
    chunk = []
    for row in rows:
        run, j, stream, mid, _, _, tags, _ = row
        if chunk:
            prev = chunk[-1]
            if (len(chunk)>=8 or [run,j-1,stream]!=prev[:3] or
                    mid in disputed or prev[3] in disputed or
                    "异常" in tags or "异常" in prev[6]):
                yield chunk
                chunk = []
        if "已二读" in tags:
            chunk.append(row)
    if chunk:
        yield chunk


def bind(review,part,index,disputed,check):
    book = review.book
    ensure(index["state"]==register.VERSION and index["publication"] is False
           and index["academic_acceptance"] is None and index["part"]==digest(part)
           and index["snapshot"]==book.snapshot==part["entry"]["snapshot"]
           and index["edition"]==part["edition"]==book.source["edition"],"stale_register")
    rows = index["rows"]
    locations, original, links = {}, {}, defaultdict(list)
    for i,row in enumerate(rows):
        if i%64==0:
            check()
        run,j,stream,mid,ranges,_,tags,uses = row
        ensure(mid not in locations and (not i or rows[i-1][:2]<row[:2]),"changed_order")
        locations[mid] = (run,stream)
        if "已二读" not in tags:
            ensure(not uses,"untouched_use")
            continue
        ref = book.evidence(ranges)
        ensure(ref["id"]==mid,"different_sentence")
        original[mid] = ref
        for uid,role,voice,pid in uses:
            if uid in review.entries:
                links[uid].append((mid,role,voice,pid))
    counts = part["summary"]["counts"]
    ensure(len(rows)==counts["first"] and len(original)==counts["second"]
           and links.keys()==review.entries.keys(),"different_coverage")
    for uid,entry in review.entries.items():
        check()
        unit = entry["unit"]
        uses = [(p["parent"]["id"],p["role"],unit["suggested_voice"],p["ref"]["id"])
                for p in entry["selected"]]
        ensure(not ({u[0] for u in uses}|set(unit["revisit"])) & set(disputed)
               and Counter(uses)==Counter(links[uid]) and any(u[1]=="supports" for u in uses)
               and all(original.get(p["parent"]["id"])==p["parent"] for p in entry["selected"])
               and len({locations[u[0]] for u in uses}|{locations[mid] for mid in unit["revisit"]})==1,
               "detached_interpretation")
    return original


def cards(review,part,index,atlas,disputed,query,check):
    book = review.book
    refs = bind(review,part,index,disputed,check)
    ensure(atlas["snapshot"]==book.snapshot and atlas["edition"]==book.source["edition"]
           and len(atlas["runs"])==len(part["summary"]["runs"]), "changed_structure")
    wanted,phrase = register.filters(query)
    groups = {g["root"]:g for g in part["summary"]["groups"]}
    for chunk in segments(index["rows"],disputed):
        check()
        run = chunk[0][0]
        section = atlas["runs"][run]
        root = part["summary"]["runs"][run]["root"]
        group = groups[root]
        ensure(run in group["runs"],"wrong_chapter")
        members, evidence, marks = {}, [], []
        for _,j,_,mid,_,label,tags,uses in chunk:
            ref = refs[mid]
            raw = "".join(book.verify(ref))
            labels = [label]+[t for t in tags if t in ("题文","标题","引语","异常","跨页","目录")]
            if "?" in raw or "？" in raw:
                labels.append("原文含问号")
            if mid in disputed:
                labels.append("待核图文")
            visible = [u for u,_,_,_ in uses if u in review.entries]
            if not uses:
                labels.append("未作引据")
            elif not visible:
                labels.append("无可用释义")
            if wanted<=set(tags+[label]):
                marks.append(raw)
            for uid in visible:
                labels.append(f"释义 {members.setdefault(uid,len(members)+1)}")
            evidence.append((ref,f"原句 {j+1} · "+"、".join(dict.fromkeys(labels))))
        if not marks:
            continue
        first,last = chunk[0][1]+1,chunk[-1][1]+1
        caption = f"区间 {run+1} · 第 {first} 至 {last} 句"
        if title:=section.get("title"):
            name = "".join(book.verify(title))
            caption = name[:70]+" · "+caption
            evidence.append((title,"区间题名 · 仅作定位"))
        else:
            name = ""
        counts = group["counts"]
        lines = [f'本组初读 {counts["first"]}/{counts["lines"]} 句，二读 {counts["second"]} 句。'
                 '按原序连读，邻句不自动充当证据。']
        gaps = sorted({n for r in group["runs"] for n in atlas["runs"][r]["gaps"]})
        if gaps:
            lines.append("本组无检索文字的 PDF 页为 "+"、".join(map(str,gaps))+"，请另看原图。")
        if group["issues"] or group["kind"]!="chapter":
            lines.append("本组结构或阅读仍有缺口，不作完整章节的判断。")
        if members:
            block, = _Comparison(review,members).cards("shared","",check)
            lines.append("下列问题和释义由机器提出。编号对应各自的引据，发言者仍待核。")
            lines.append(block["text"])
            evidence.extend(block["evidence"])
        else:
            lines.append("此处没有可展示的机器释义。")
        text = "\n".join(lines)
        if phrase and not (any(phrase in s for s in marks) or
                           not wanted and (phrase in name or phrase in text)):
            continue
        stamp = digest([VERSION,book.snapshot,group["id"],chunk,list(members),text])
        yield dict(id=stamp,kind=caption,text=text,evidence=evidence)
