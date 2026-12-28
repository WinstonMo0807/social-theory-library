"""Read-only presentation of recoverable duplicate assignments. Never amend the reading record."""
from collections import defaultdict

from catalog.services.academic_reading import digest, ensure
from catalog.services.research import compilation_receipts, repeat_review as repair, book_review
from catalog.services.research import pending_context
from context_desk import artifact

VERSION = "repeat-desk-2"
REASONS = dict(fields="字段不全", codes="分句编号无效", category="类别不明", text="文字格式有误",
               repeated="同一提议重复出现", missing_basis="缺少必要内容", same_clause="同一分句多次使用")


def reason(item, code):
    if code == "missing_basis":
        absent = [name for name in ("问题","释义","依据") if not (
            item[name].strip() if type(item[name]) is str else item[name])]
        ensure(absent, "missing_reason")
        return "缺" + "、".join(absent)
    if code == "same_clause":
        seen = defaultdict(list)
        for name in repair.oc.FUNCTIONS:
            codes = item.get(name)
            if type(codes) is not list or not all(type(n) is str for n in codes):
                return REASONS[code]
            for n in codes:
                seen[n].append(name)
        effects = []
        for uses in seen.values():
            if len(uses)<2:
                continue
            effects.append("同栏重复编号" if len(set(uses))==1 else "一处多用（"+"、".join(dict.fromkeys(uses))+"）")
        ensure(effects,"missing_repeat")
        return "、".join(dict.fromkeys(effects))
    return REASONS[code]


def pending_card(book, record, raw, rows, parts, query, *, disputed=None):
    """Display holds alongside actual source sentences without adding any proposed reading to the graph."""
    ensure(raw["待查"]==record["check"] and [r.proof["id"] for r in rows]==[c["id"] for c in record["coverage"]],
           "different_packet")
    labels = {r.proof["id"]:i for i,r in enumerate(rows,1)}
    refs = [(r.proof,f"原句 {labels[r.proof['id']]} · 核读语境") for r in rows]
    lines = ["机器暂缓提议与待查说明，未获确认。原句只供核读，各项分别列出。"]
    if record["check"]:
        lines.append("本段待查　"+record["check"])
    if any(c["state"] == "原文异常" for c in record["coverage"]):
        lines.append("有原文异常提示，请先核对原图。")
    used = {}
    for pos, code in record["holds"]:
        item = raw["判断"][pos]
        lines.append(f"提议 {pos+1} · {reason(item,code)}")
        if code in ("fields","codes","text","category"):
            lines.append("字段或编号未通过检查，不推断它对应的引文。")
            continue
        for name in ("问题","释义","范围"):
            value = item.get(name)
            if type(value) is str and 0<len(value)<=500 and "\x00" not in value:
                lines.append(name+"　"+value)
        if item.get("发言") in repair.oc.au.VOICES and item.get("语气") in repair.oc.au.STANCES:
            lines.append(f'机器初判　{item["发言"]} · {item["语气"]}，发言归属待核')
        assignments = defaultdict(list)
        for name in repair.oc.FUNCTIONS:
            codes = item.get(name)
            if type(codes) is not list or not all(type(n) is str and n in parts for n in codes):
                lines.append(name+"　编号无法核对")
                continue
            for n in codes:
                if name not in assignments[n]:
                    assignments[n].append(name)
                _, ref, parent = parts[n]
                if n not in used:
                    i = labels[parent["id"]]
                    ensure(rows[i-1].proof == parent, "different_parent")
                    used[n] = len(used)+1
                    refs.append((ref, f"选段 {used[n]} · 原句 {i}"))
            if codes:
                lines.append(name+"　"+"、".join(str(used[n]) for n in codes))
        for n, names in assignments.items():
            if len(names) > 1:
                lines.append(f"选段 {used[n]} 同时列为{'和'.join(names)}，请分辨各自对应的判断。")
    hints, context = pending_context.reading_aid(book, record, raw, rows, disputed)
    lines.extend(hints)
    refs.extend(context)
    for ref,_ in refs:
        book.verify(ref)
    if query and not any(query in l for l in lines) and not any(
            query in "".join(book.verify(ref)) for ref,_ in refs):
        return None
    return dict(id=digest([VERSION,"pending",record["id"]]), text="\n".join(lines), evidence=refs,
                kind=f'待核原段 · 暂缓 {len(record["holds"])} 项 · 待查说明 {int(bool(record["check"]))} 处')


def cards(review, records, data, query, check, *, include_pending=False, disputed=None):
    book = review.book
    oc = repair.oc
    pending = defaultdict(list)
    for r in records:
        if not all(e["unit"]["id"] in review.entries for e in r["entries"]):
            continue
        if (include_pending and (r["holds"] or r["check"])) or any(code == "same_clause" for _,code in r["holds"]):
            pending[r["source"]["initial"]].append(r)
    if not pending:
        return
    entry = data["entry"]
    queue = artifact(data["queue"])
    ledger = artifact(entry["ledger"])
    fetch = compilation_receipts.bound(artifact, ledger, entry)
    model = queue["model"]
    packets = oc.packets(book, book.plan(check,780), artifact(queue["atlas"]), queue, ledger,
                         model, lambda k:fetch(k, ledger["replies"][k]), check)
    for packet, rows in packets:
        for r in pending.pop(packet.handle, []):
            source = r["source"]
            answer = fetch(source["input"], source["response"])
            a, b = r["start"], r["stop"]
            fn = oc.retry_request if source.get("retry_of") else oc.request
            raw = oc.cr.rv.reply(fn(book,rows,a,b,model),model,answer)
            _, parts = oc.clauses.sections(book,rows[a:b])
            if include_pending:
                check()
                ensure(oc.bind(book,rows,packet,a,b,model,answer)==r, "changed_hold")
                result = pending_card(book,r,raw,rows[a:b],parts,query,disputed=disputed)
                if result is not None:
                    yield result
                continue
            by_id = {ref["id"]:ref for _,ref,_ in parts.values()}
            for pos, reason in r["holds"]:
                check()
                if reason != "same_clause":
                    continue
                try:
                    result = repair.review(book,r,packet,rows,model,answer,pos)
                except ValueError as exc:
                    if str(exc) not in {"multiple_roles","duplicate_proposal","missing_basis","text","category","fields"}:
                        raise
                    continue
                item = raw["判断"][pos]
                refs = [(by_id[rid], f"待核{book_review.ROLES[role]}") for role,rid,_ in result["evidence"]]
                lines = ["机器提议，尚未编入工作稿。重复编号只列一次，保留首次出现顺序。",
                         "拟问　"+item["问题"], "释义　"+item["释义"],
                         "适用范围　"+(item["范围"].strip() or "未明")]
                if result["revisit"]:
                    lines.append("需补查可能遗漏的限定、反证或修正。")
                if any(c["state"] == "原文异常" for c in r["coverage"]):
                    lines.append("这段文字有初读异常提示，请先核对原图。")
                if query and not any(query in l for l in lines) and not any(
                        query in "".join(book.verify(ref)) for ref,_ in refs):
                    continue
                yield dict(id=digest([VERSION,result]), text="\n".join(lines), evidence=refs,
                           kind=f'重复编号 · {len(result["edits"])} 次多填 · {len(refs)} 处待核选段')
    ensure(not pending, "missing_held_packet")
