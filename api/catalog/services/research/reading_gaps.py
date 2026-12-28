"""Start from uncovered original lines, including readings without any proposed interpretation."""
from collections import Counter

from ..academic_reading import digest,ensure
from . import book_review as br

VERSION = "book-review-gaps-1"
HOLD = dict(same_clause="同一分句分配了多种作用",missing_basis="缺少直接依据",
            repeated="同一回复内重复",fields="字段不完整",codes="分句编号有误",
            category="类型不明",text="文本格式有误")


def cards(review,records,query,check):
    for r in records:
        check()
        # Do not revive draft material that is outside the current private view.
        if any(e["unit"]["id"] not in review.entries for e in r["entries"]):
            continue
        need = [c for c in r["coverage"] if not c["uses"] or c["state"]=="原文异常"]
        if not need and not r["holds"] and not r["check"].strip():
            continue
        by_id = {c["id"]:c for c in r["coverage"]}
        evidence,lines = [],[]
        if r["holds"]:
            totals = Counter(HOLD[k] for _,k in r["holds"])
            lines.append("结构核验未过　"+"、".join(f"{name} {n} 项" for name,n in totals.items()))
        if r["check"].strip():
            lines.append("机器待查　"+r["check"])
        for i,ref in enumerate(r["context"],1):
            c = by_id.get(ref["id"])
            label = f"〔{i}〕"
            if c is None:
                label+="相邻语境"
            elif c["state"]=="原文异常":
                label+="疑似原文异常"
                rows = {}
                for uid,role,_ in c["uses"]:
                    rows.setdefault(uid,[]).append(br.ROLES[role])
                label+=f" · {len(rows)} 份释义选用" if rows else " · 未选用"
                for uid,roles in rows.items():
                    lines.append(f'〔{i}〕待核 · {"、".join(dict.fromkeys(roles))} · '+
                                 review.entries[uid]["unit"]["statement"])
            elif not c["uses"]:
                label+=f'未选用 · 初读{c["label"]}'
            else:
                label+="段内其他原句"
            evidence.append((ref,label))
        ensure(set(by_id)<={ref["id"] for ref,_ in evidence},"missing_context")
        if not lines:
            lines.append("回看这段原文，核对是否遗漏限定、反证或其他可独立使用的材料。")
        if query and not any(query in l for l in lines) and not any(
                query in "".join(review.book.verify(ref)) for ref,_ in evidence):
            continue
        yield dict(id=digest([VERSION,review.book.snapshot,r["id"]]),kind="原文待查 · "+
                   f'{sum(not c["uses"] for c in need)} 句未选用，'+
                   f'{sum(c["state"]=="原文异常" for c in need)} 句异常提示',
                   text="\n".join(lines),evidence=evidence)


WORDING = "unselected-wording-1"
WORDING_QUERY = "#未引措辞"


def unselected(view, records, term, disputed, check):
    """One source cue per card, even with zero drafts. Never stitch evidence across interpretations."""
    from . import scope_evidence as se
    blocked = set(disputed)
    seen = set()
    for record in records:
        check()
        if any(ref["id"] in blocked for ref in record["context"]):
            continue
        if any(e["unit"]["id"] not in view.entries for e in record["entries"]):
            continue
        _,parents,_ = se.marks.prepare(view.book,record)
        by_parent = {r["id"]:{} for r in parents}
        for entry in record["entries"]:
            unit = entry["unit"]["id"]
            ensure(view.entries[unit]==entry and unit in view.packets[record["id"]],"different_draft")
            for piece in entry["selected"]:
                parent = piece["parent"]
                interval = se.argument_roles.interval(view.book,parent,piece["ref"])
                by_parent[parent["id"]].setdefault(unit,[]).append((*interval,piece["role"]))
        for parent,summary in zip(parents,record["coverage"],strict=True):
            check()
            mid = parent["id"]
            ensure(mid not in seen and mid==summary["id"],"duplicate_sentence")
            seen.add(mid)
            text = "".join(view.book.verify(parent))
            if term and term not in text:
                continue
            assignments = by_parent[mid]
            for kind,start,end,risk in se.wording(text):
                status = {se.coverage(start,end,spans)[0] for spans in assignments.values()}
                if "selected" in status:
                    continue
                cue = se.ar.speech.notes.narrow(view.book,parent,start,end)
                ensure(text[start:end]=="".join(view.book.verify(cue)),"changed_wording")
                if cue["id"] in blocked:
                    continue
                reason = ("这批原文没有可核的工作稿" if not record["entries"] else
                          "这句未被选用" if not assignments else
                          "没有一份稿件完整选中这处措辞" if "partial" in status else
                          "只选了同句别处")
                lines = [reason+"。请回原文判断它限制了谁的哪项论述。", "未进入引据不等于漏掉有效条件。"]
                if risk or summary["label"] in ("引述","访谈","原文异常","注释") or any(
                        w in text for w in '“”「」『』"'):
                    lines.append("先查引号、发言者、语气和原文边界。")
                label = se.KINDS[kind]+"措辞"
                evidence = [(cue,"〔1〕"+label)]
                if parent["id"]!=cue["id"]:
                    evidence.append((parent,"〔2〕原句"))
                yield dict(id=digest([WORDING,view.book.snapshot,record["id"],mid,cue["id"],kind]),
                           kind="未引措辞 · "+label, text="\n".join(lines),evidence=evidence)


def caution(cards,records):
    """Annotate existing cards by their original evidence, keeping positions and ids stable."""
    flagged = {c["id"] for record in records for c in record["coverage"] if c["state"]=="原文异常"}
    for card in cards:
        if not flagged or not any(ref["id"] in flagged for ref,_ in card["evidence"]):
            yield card
            continue
        evidence = [(ref,label+(" · 疑似原文异常" if ref["id"] in flagged else ""))
                    for ref,label in card["evidence"]]
        yield dict(card,text="本卡含初读标为异常的原句。请先核对原页，另见「原文待查」。\n"+card["text"],
                   evidence=evidence)
