"""Show prior hypotheses alongside the new reading only on the original, still eligible evidence."""
VERSION = "argument-history-3"
FILTERS = ("#改判","#旧线索","#曾截断","#理由待核","#发言待核","#反证与修正")


def require(flag):
    if not flag:
        raise ValueError("different_argument_history")


def comparison(current,previous):
    """The unit of comparison is a position and directed function. Never pool model votes."""
    def repeated(row):
        return {(r["index"],r["predicate"]) for r in row["links"] if len(r["links"])==2}
    changes = sum(s=="作用有分歧" for side in current["decisions"] for _,_,_,s in side)
    if previous is None:
        return changes,None
    require(all(previous[k]==current[k] for k in ("window","run","first","anchor","originals","origins")))
    return changes,repeated(previous)-repeated(current)


def match(query,flags,text,evidence,book):
    prefix,_,rest = query.partition(" ")
    if prefix in FILTERS:
        if prefix not in flags:
            return False
        query = rest.strip()
    return not query or query in text or any(query in "".join(book.verify(r)) for r,_ in evidence)


def reports(report,ordinal,ed,fetch):
    """An earlier experiment confers no read right. The caller opened this edition afresh."""
    from . import chapter_arguments as ca
    from ..academic_reading import digest
    plan = fetch(report["plan"])
    if not plan.get("control"):
        return None
    head = dict(state=ca.VERSION,checkpoint=plan["control"],scope=report["scope"],register=report["register"])
    old = ca.available(head,report["scope"],report["register"],fetch)
    prior = fetch(old["plan"])
    n = str(ordinal)
    require(all(plan[k]==report[k]==old[k]==prior[k] for k in ("scope","model","register"))
            and plan["opening"]==prior["opening"] and plan["summary"]==prior["summary"]
            and digest(plan)==report["plan"] and digest(prior)==old["plan"]
            and plan["requests"][n][0]==prior["requests"][n][0]==report["books"][ed][0]["window"])
    held = old["holds"].get(n)
    if held:
        require(ed not in old["books"] and held[0] in prior["requests"][n][1:])
        if held[1]=="incomplete":
            receipt = dict(input=held[0],status="incomplete")
            require(fetch(digest(["argument-incomplete",held[0]]),digest(receipt))==receipt)
        return old,held[1]
    row, = old["books"][ed]
    require([row["window"],*[a for a,s in row["answers"]]]==prior["requests"][n])
    return old,None


def prior_lines(entry,missing,fetch,names):
    """Emit both original readings, including disagreements. No old claim gets accepted."""
    first = entry["first"]
    marks = {}
    lines = []
    for v,(handle,stamp) in enumerate(entry["answers"]):
        data = fetch(handle,stamp)["reply"]
        run = "整段初次" if v==0 else "整段复读"
        lines.extend([f'【{run}】{data["问题"] or "问题未明"}',
                      f'中心句释义　{data["释义"] or "未判定"}（发言建议　{data["发言"]}）',
                      f'范围　{data["范围"] or "未写明"}'])
        if not data["联系"]:
            lines.append("未提出直接联系。")
        for link in data["联系"]:
            k = int(link["句"])
            i = 81-k if v else k-11
            role = link["作用"]
            tag = " · 旧线索待核" if (i,names[role]) in missing else ""
            lines.append(f'第 {first+i+1} 句建议作{role}{tag}　{link["原意"]}'
                         f'（发言建议　{link["发言"]}）　{link["理由"]}')
            marks.setdefault(i,[]).append(run+role)
        if data["待查"].strip():
            lines.append("待查　"+data["待查"])
    return lines,marks


def field_review(entry,previous,fetch):
    """Reopen the validated rows. A full field may be complete. Never infer truncation or authorship."""
    from collections import defaultdict
    speakers = defaultdict(set)
    full = defaultdict(list)
    for v,chain in enumerate(entry["steps"]):
        for h,s in chain[1:]:
            for code,detail in fetch(h,s)["reply"].items():
                i = 81-int(code) if v else int(code)-11
                speakers[i].add(detail["发言"])
                if len(detail["理由"])==80:  # argument-steps-1 detail schema, counted before stripping
                    full[i].append("复读" if v else "初次")
    if previous:
        for v,(h,s) in enumerate(previous["answers"]):
            for item in fetch(h,s)["reply"]["联系"]:
                i = 81-int(item["句"]) if v else int(item["句"])-11
                speakers[i].add(item["发言"])
    notes = []
    marks = defaultdict(list)
    flags = set()
    if full:
        flags.add("#理由待核")
        notes.append(f"分步理由有 {sum(map(len,full.values()))} 次写满 80 字，涉及 {len(full)} 句。"
                     "请对原文检查理由是否完整。")
        for i,runs in full.items():
            marks[i].append("和".join(runs)+"理由写满")
    for i,values in sorted(speakers.items()):
        if len(values)>1:
            flags.add("#发言待核")
            marks[i].append("发言待核")
            notes.append(f'第 {entry["first"]+i+1} 句发言建议不一（{"、".join(sorted(values))}）。')
    if "#发言待核" in flags:
        notes.append("请核对原句和引述边界。未明表示缺少判断。")
    return flags,notes,marks


def challenge_review(entry, previous):
    """A counterexample and a change of position can coexist. Neither entails the other."""
    from collections import defaultdict
    roles = defaultdict(set)
    for run in entry["decisions"]:
        for pos, first, second, _ in run:
            roles[pos].update({first, second} & {"反证", "修正"})
    if previous:
        # Both reports have already been reconstructed against the same ordered originals.
        comparison(entry, previous)
        for edge in previous["links"]:
            name = {"opposes": "反证", "revises": "修正"}.get(edge["predicate"])
            if name:
                roles[edge["index"]].add(name)
    marks = {}
    for i, kinds in sorted(roles.items()):
        if kinds:
            require(0 <= i < len(entry["originals"]) and i != entry["anchor"])
            marks[i] = "与".join(k for k in ("反证", "修正") if k in kinds)+"待辨"
    notes = []
    if marks:
        notes.append("【反证与修正】核对反例是否落在原判断的范围内。若有人提出修正，"
                     "请找出谁改了哪一条说法、改成什么。反例本身不能证明原作者改变了立场。")
        for i, label in marks.items():
            notes.append(f'第 {entry["first"]+i+1} 句　{label}。')
    return notes, marks


def cards(review,part,index,records,blocked,report,fetch,query,check):
    from . import chapter_arguments as ca, argument_steps as steps
    from ..academic_reading import digest
    args = (review,part,index,records,blocked)
    ed = review.book.source["edition"]
    if report["version"]!=steps.VERSION or not report["books"].get(ed):
        yield from ca.cards(*args,report,fetch,query,check)
        return
    check()
    pair = reports(report,part["ordinal"],ed,fetch)
    if pair is None:
        yield from ca.cards(*args,report,fetch,query,check)
        return
    previous,held = pair
    card, = ca.cards(*args,report,fetch,"",check)
    current, = report["books"][ed]
    require(card["id"]==digest(current))
    flags = set()
    history = []
    if held:
        if held=="incomplete":
            flags.add("#曾截断")
            history.append("整段判读曾截断。该轮未成对，不能算无联系。")
        else:
            history.append("整段判读暂缓，未纳入对照。")
        previous_row = None
    else:
        # Reconstruct even the prior graph and edition from the currently opened packets.
        previous_row, = previous["books"][ed]
        old, = ca.cards(*args,previous,fetch,"",check)
        require(old["id"]==digest(previous_row) and
                [r for r,_ in old["evidence"]]==[r for r,_ in card["evidence"]])
    changes,missing = comparison(current,previous_row)
    marks = {}
    if changes:
        flags.add("#改判")
    if previous_row is not None:
        if missing:
            flags.add("#旧线索")
        lines,marks = prior_lines(previous_row,missing,fetch,ca.ROLES)
        history.append(f"整段两次同处同作用、分步未重复的旧线索 {len(missing)} 处。")
        if missing:
            numbers = "、".join(str(current["first"]+i+1) for i,_ in sorted(missing))
            history.append(f"先核第 {numbers} 句。")
    history.append(f"分步判读中，初判与展开理由的作用有 {changes} 次不同。")
    notes, challenges = challenge_review(current, previous_row)
    if challenges:
        flags.add("#反证与修正")
        history.extend(notes)
        for i, label in challenges.items():
            marks.setdefault(i, []).append(label)
    more,notes,fields = field_review(current,previous_row,fetch)
    flags.update(more)
    history.extend(notes)
    for i,detail in fields.items():
        marks.setdefault(i,[]).extend(detail)
    history.append("两种方法都来自同一模型。分歧不构成撤稿依据。")
    if previous_row is not None:
        history.extend(lines)
    history.append("【分步记录】")
    text = "\n".join([*history,card["text"]])
    evidence = [(r,"、".join([role,*marks.get(i,[])])) for i,(r,role) in enumerate(card["evidence"])]
    check()
    if match(query,flags,text,evidence,review.book):
        yield dict(card,text=text,evidence=evidence)
