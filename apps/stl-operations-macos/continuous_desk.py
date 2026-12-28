"""Local continuous reading. Re-open only selected books and never elevate machine judgments."""
from uuid import UUID
from django.contrib.auth import get_user_model

from catalog.models import Work
from catalog.services.academic_reading import authorized_volume, digest, ensure
from catalog.services.academic_wiki import page_link
from catalog.services.retrieval import chapter_map as cm, continuous_review as review
from catalog.services.retrieval import continuous_focus as focus, continuous_links as links, quotation_scope
from catalog.services.retrieval import continuous_clauses as clauses
from blind_review import BASE, read, verify_directory
from chapter_catalog import allowed, MANIFEST, TRAVERSAL
from context_desk import access, artifact, guard, LABELS


AUDIT = "76252f8e5bbe31338e0c246a874b45760d30cb3d23bdcb3209a2535db80f7ceb"
CLAUSES = "0456a100b1fb3b7b0ab56a7d6f27952fb3d1ba3f9fbc272512011c4a4f0a1c8c"
VIEWS = ("lines", "notes", "quotes", "links")
FLAGS = dict(quoted_before="复核引语起点", quote_continues="复核引语终点", nested="引号嵌套",
             entered="此句开头在配对符号内", leaves="配对符号延续到后句",
             ambiguous="引号边界有歧义", word_internal="词内标点",
             unmatched_close="缺前引号", unmatched_open="缺后引号",
             straight="直引号", repeated_opener="连续开引号", mixed_closers="引号不配对",
             physical_join="跨物理页", window_join="跨处理窗口", open_right="句尾待补",
             check_comparability="核对可比条件", image_gap="区间内有无文字页", check_support="核对依据的作用",
             same_clause="同一分句仍有多种作用", weak_basis="直接依据不足",
             unrecovered_supports="未重获依据", unrecovered_qualifies="未重获限定",
             unrecovered_opposes="未重获异议", different_sentence="两次所选原句不同",
             uncertain_heading="核对章题", reported_or_note="核对转述或注释",
             missing_term="所提词未在依据中找到", missing_speaker_frame="姓名缺少直接发言依据",
             voice_without_explicit_frame="发言者缺少明示依据", check_omitted_context="有遗漏语境待查",
             interpretation="核释义", check_voice_and_scope="核归属和范围")
USE = dict(supports="所据原句", qualifies="所列限定", opposes="所列异议", context="补读语境")
HOLD = dict(multiple_roles_need_clauses="同句承担不同作用，需分句辨析", missing_basis="缺判断或直接依据",
            indices="引用编号不合要求", field="字段不合要求", fields="缺少项目", repeated_proposal="重复提案")
DIRECTION = dict(within="同版远处", edition="同作品另一版", across="不同作品")


def pieces(book, ref, label):
    parts = book.verify(ref)
    for i,(s,exact) in enumerate(zip(ref["segments"],parts,strict=True)):
        url = page_link(dict(ref,segments=[s]))
        yield dict(key=digest([ref["id"],i,label]),url=url,exact=exact,role=label,
                   voice=f"页内字符 [{s['start']}, {s['end']})", page=s["page_number"],
                   edition=ref["edition"],start=s["start"],end=s["end"])


def describe(flags):
    return " · ".join(FLAGS.get(f,"需核上下文") for f in flags)


def line_blocks(book, title, rows, roles, states):
    for i,row in enumerate(rows,1):
        key = row.proof["id"]
        hints = [LABELS[v] for v in row.signals]
        yield dict(id=key,title=f"{title} · 第 {i} 句",kind="机器初判 · "+roles[key],
                   text=" · ".join(filter(None,[describe(states[i-1]),*hints])) or "结合上下文核对",
                   proofs=list(pieces(book,row.proof,"原句")))


def quote_blocks(book, title, plan, run, audit, check):
    result = quotation_scope.audit(book,plan,run,check)
    ensure(result["id"]==audit["quote_id"],"changed_punctuation")
    records = sorted(result["records"],key=lambda r:r["open"] or r["close"])
    for r in records:
        refs = quotation_scope.markers(book,r)
        proofs = []
        for ref in refs:
            seg, = ref["segments"]
            n,x = seg["page_number"],seg["start"]
            context = book.evidence([(n,max(0,x-34),min(len(book.pages[n-1].text),x+35))])
            proofs.extend(pieces(book,context,f"符号在字符 {x}"))
        yield dict(id=digest([book.snapshot,r]),title=title,kind="标点配对" if len(refs)==2 else "单处标点",
                   text=describe(r["flags"]) or "标点成对，发言者待核", proofs=proofs)


def proposals(book, title, rows, records, entries, label, reviews=None):
    for record,(a,b,*_) in zip(records,entries,strict=True):
        heading = f"{title} · {label} · 第 {a+1} 至 {b} 句"
        for node in record["nodes"]:
            proofs = []
            for evidence in node["evidence"]:
                ref = evidence["ref"]
                role = evidence["role"]
                if role != "context" or ref["id"] in node["revisit"]:
                    proofs.extend(pieces(book,ref,USE[role]))
            text = [node["statement"], "机器推测发言者为"+node["suggested_voice"]+"，归属未核。"]
            if node["term"]:
                text.append("依据中的原词　"+node["term"])
            text.append(describe(node["review_flags"]))
            if record["check"]:
                text.append("待查　"+record["check"])
            yield dict(id=node["id"],title=node["question"],kind=heading+" · "+node["kind"],
                       text="\n".join(text),proofs=proofs)
        if record["holds"] or record["empty"]:
            reasons = [HOLD[v] for _,v in record["holds"]] or ["没有独立提案"]
            proofs = []
            retry = (reviews or {}).get(record["input"])
            if retry:
                reasons.extend(["待核问题　"+retry["question"],"待核释义　"+retry["statement"],
                                "分句复查（机器）　"+retry["coverage"],describe(retry["flags"]),retry["concern"]])
                for v in retry["selected"]:
                    proofs.extend(pieces(book,v["ref"],"分句复查 · "+USE[v["role"]]))
            for row in rows[a:b]:
                proofs.extend(pieces(book,row.proof,"回查原句"))
            yield dict(id=digest([record["input"],"hold"]),title=heading,kind="暂缓收录",
                       text="\n".join(filter(None,[*reasons,record["check"]])),proofs=proofs,
                       checked=bool(retry))


def compare(volumes, origins, seeds, check):
    if not seeds:
        return
    for target in volumes.values():
        candidates,_ = links.scan(target,seeds,check)
        graph = links.graph(origins,candidates)
        for entry in candidates:
            row = entry["record"]
            if row["id"] not in graph.nodes:
                continue
            node = graph.nodes[row["origin"]]
            source = volumes[node["edition"]]
            proofs = []
            for e in node["evidence"]:
                if e["role"] != "context":
                    proofs.extend(pieces(source,e["ref"],USE[e["role"]]))
            signal, = target.verify(entry["signal"])
            proofs.extend(pieces(target,entry["line"],"对读原句"))
            yield dict(id=row["id"],title=node["question"],kind=DIRECTION[row["direction"]]+" · "+LABELS[row["cue"]],
                       text=f"两处都有「{node['term']}」。对读句中有「{signal}」，是否相关待核。",proofs=proofs)


def inspect(book, meta, title, view, inputs, check):
    ledger, plans, tags, summary, audit = inputs
    ed = book.source["edition"]
    entry = ledger["editions"][ed]
    number = str(entry["index"])
    saved = plans["books"][number]
    seal = audit["candidates"][ed]
    ensure(book.source == meta["source"] and entry["old"] == meta["ledger"] and
           entry["snapshot"] == book.snapshot and saved["atlas"] == meta["atlas"],"source")
    plan = book.plan(check,780)
    outline = cm.intervals(book,plan,artifact(*meta["segmentation"]),check)
    outline["pointers"] = list(cm.pointers(book,outline,check))
    model = ledger["model"]
    rows,roles = review.assignments(book,plan,outline,saved,model,
                                     lambda k:artifact(k,tags["replies"][k]),check)
    ensure(digest(roles) == entry["tags"],"wrong_labels")
    run = saved["run"]
    if view == "lines":
        from passage_desk import boundaries
        states = boundaries(book,plan,run,rows,seal,check)
        return line_blocks(book,title,rows,roles,states)
    if view == "quotes":
        return quote_blocks(book,title,plan,run,seal,check)
    receipt = summary["books"][number]
    records, notebook = review.replay(book,rows,roles,model,saved,receipt,artifact,check,compiler=focus)
    if view == "links":
        return notebook, list(links.probes(book,notebook,run))
    retry = read("continuity-1/clauses.json",CLAUSES)
    ensure(retry["audit"]==AUDIT and retry["state"]=="held" and retry["model"]==model,"wrong_review")
    reviews = {}
    for record,(a,b,k,stamp,_) in zip(records,receipt["entries"],strict=True):
        if record["holds"] != [[0,"multiple_roles_need_clauses"]]:
            continue
        check()
        handle,seal_hash,expected = retry["entries"][k]
        trial = clauses.bind(book,run,rows,a,b,model,roles,artifact(k,stamp),artifact(handle,seal_hash))
        ensure(digest(trial)==expected,"changed_review")
        reviews[k] = trial
    result = list(proposals(book,title,rows,records,receipt["entries"],"问题提纲",reviews))
    for item in seal["extra"]:
        check()
        a,b,k,stamp,expected = item
        draft = review.cn.bind(book,run,rows,a,b,model,roles,artifact(k,stamp))
        ensure(digest(draft)==expected,"changed_extraction")
        result.extend(proposals(book,title,rows,[draft],[item],"逐条提取试样"))
    return result


def receipts():
    for folder in (BASE, BASE/"discourse-1", BASE/"continuity-1"):
        verify_directory(folder)
    audit = read("continuity-1/audit.json",AUDIT)
    ledger = read("continuity-1/ledger.json",TRAVERSAL)
    plans = read("continuity-1/plan.json",ledger["plan"])
    tags = read("continuity-1/roles.json",ledger["replies"])
    summary = read("continuity-1/focus.json",audit["focus"])
    ensure(audit["ledger"]==TRAVERSAL and audit["status"]=="private_review" and
           audit["prior"]==ledger["prior"]==plans["scope"]==MANIFEST and
           tags["plan"]==ledger["plan"] and ledger["replies"]==summary["roles"] and
           summary["state"]=="unreviewed" and summary["model"]==plans["model"]==ledger["model"],"scope")
    return ledger, plans, tags, summary, audit


def open_continuous(user, request):
    access(user)
    check = guard()
    check(True)
    selected = request.get("editions")
    query = request.get("query","")
    view = request.get("view")
    ensure(request.get("section") == "continuous" and request.get("discourse") is True and
           type(selected) is list and len(selected)<=2 and all(type(k) is str for k in selected) and
           len(selected)==len(set(selected)) and view in VIEWS and type(query) is str and
           len(query)<=500 and "\x00" not in query and
           not set(request)-{"op","section","discourse","editions","query","view"},"bad_request")
    query = query.strip()
    inputs = receipts()
    manifest = read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    statuses,books = allowed(user,manifest,selected)
    pilot = set(inputs[0]["editions"]) & books.keys()
    ensure(view=="links" or set(selected)<=pilot,"unavailable")
    titles = {str(k):t for k,t in Work.objects.filter(pk__in=[v["work"] for v in books.values()])
              .values_list("pk","title")}
    shelf, blocks, origins, seeds, volumes = [], [], [], [], {}
    for ed,item in books.items():
        if view!="links" and ed not in pilot:
            continue
        title = titles[item["work"]]
        label = "试读区间" if ed in pilot else "可作对读"
        url = page_link(dict(asset=str(UUID(item["asset"])),rev=str(UUID(item["rev"])),segments=[dict(page_number=1)]))
        shelf.append(dict(id=ed,title=title,info=label+" · "+ed[:8],url=url,pilot=ed in pilot))
        if ed not in selected or not pilot.intersection(selected):
            continue
        check()
        book = authorized_volume(item,statuses,check)
        volumes[ed] = book
        if ed in pilot:
            value = inspect(book,manifest[ed],title,view,inputs,check)
            if view=="links":
                notebook, probes = value
                origins.append(notebook)
                seeds.extend(probes)
            else:
                blocks.extend(value)
    if view=="links":
        blocks.extend(compare(volumes,origins,seeds,check))
    check(True)
    if query:
        def matches(b):
            return (any(query in b[k] for k in ("kind","title","text")) or
                    any(query in p["exact"] for p in b["proofs"]) or
                    (view=="lines" and query in "".join(p["exact"] for p in b["proofs"])))
        blocks = [b for b in blocks if matches(b)]
    fresh = get_user_model().objects.filter(pk=user.pk,is_active=True).first()
    if fresh is None:
        raise PermissionError
    ensure(allowed(fresh,manifest,selected)==(statuses,books), "changed_scope")
    check(True)
    message = dict(lines="顺序显示选定区间的原句，跨页逐页回读。遇到无正文页须核对图版。",
                   quotes="按标点找配对和缺口。配对不能确定谁在说话。",
                   notes="每组至多一个机器提纲。试样另列。先查限定与异议，再核归属。",
                   links="选择试读版查同书远处，另选一版可跨书对读。相同字词不证明同义或承继。")[view]
    if view=="links" and not origins:
        message = "请至少选一部标着试读区间的书。"+message
    elif not selected:
        message = "请选择一版或两版。"+message
    else:
        message = f"所选范围显示 {len(blocks)} 条，均待核。"+message
    return dict(shelf=sorted(shelf,key=lambda b:(not b["pilot"],b["title"],b["id"])),hits=[],
                blocks=blocks,stamp=AUDIT,message=message)
