"""Private page-level review inside the existing Mac whole-book desk. No decisions or OCR writes."""
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from catalog.models import RevisionPage, Work
from catalog.services.academic_reading import digest, ensure
from catalog.services.academic_wiki import page_link
from catalog.services.research import book_review, scan_dependencies, scan_excerpts, scan_worklist
from catalog.services.research.source_use_impact import InputRanges, role_difference
from catalog.services.retrieval import report_book as paging
from blind_review import BASE, last, read, verify_directory
from book_review_desk import reopen
from chapter_catalog import MANIFEST, allowed, current_operator
from context_desk import artifact
from continuous_desk import pieces
from ordered_desk import compilation, latest

VERSION = "scan-page-desk-2"
OBSERVATIONS = dict(same="两份文字相同",different="文字差异",spaces="空白差异",segmentation="切分不同",
                    not_aligned="未对齐",unchecked="未比对")
FILTERS = {"文字差异","未比对","多稿共用","用途不同","同段异用","仅作语境"}


def heads():
    return tuple(last(BASE/module.STATUS) for module in
                 (book_review,scan_dependencies,scan_excerpts,scan_worklist))


def current_worklist(branch, state):
    knowledge,layout,images,index = state
    if not index or not images or not layout:
        return None
    source = branch["checkpoint"]
    if any(head.get("source")!=source for head in (index,images,layout)):
        return None
    report = artifact(index["checkpoint"])
    ensure(report["version"]==index["version"]==scan_worklist.VERSION and report["source"]==source
           and index["state"]=="private_page_review" and report["published"] is False
           and report["visual_review"] is report["academic_acceptance"] is None
           and report["code"][1]==sha256(Path(scan_worklist.__file__).read_bytes()).hexdigest(),
           "invalid_worklist")
    if (report["knowledge"],report["layout"],report["checks"])!=tuple(
            head["checkpoint"] for head in (knowledge,layout,images)):
        return None
    ensure(layout["state"]=="private_layout_trial" and layout["knowledge"]==knowledge["checkpoint"]
           and images["state"]=="image_comparison" and report["counts"]["pages"]==len(report["pages"])
           and len({p["page"] for p in report["pages"]})==len(report["pages"]), "invalid_dependencies")
    return report


def parse(query):
    parts = query.strip().split(maxsplit=1)
    if parts and parts[0].startswith("#"):
        tag = parts[0][1:]
        ensure(tag in FILTERS,"unknown_filter")
        return tag,parts[1] if len(parts)>1 else ""
    return "",query.strip()


def flags(row):
    result = set()
    if not row["uses"]:
        result.add("仅作语境")
    for block in row["blocks"].values():
        state = OBSERVATIONS[block["observation"]]
        if state in FILTERS:
            result.add(state)
        uses = block["uses"]
        if len({u[0] for u in uses})>1:
            result.add("多稿共用")
        same,other = role_difference(uses)
        if same or other:
            result.add("用途不同")
        if same:
            result.add("同段异用")
    return result


def page_blocks(book, row, snap, parents, *, inputs=None):
    """Recheck block membership by ordered coordinates. Never locate a repeated quote by text alone."""
    n,pid = row["number"],row["page"]
    ensure(1<=n<=len(book.pages) and snap.page_number==n and snap.text_source=="ocr"
           and row["revision"]==book.source["rev"]==str(snap.document_revision_id)
           and row["snapshot"]==book.snapshot and pid==str(snap.pk)==book.pages[n-1].key
           and row["checksum"]==snap.content_hash==book.pages[n-1].checksum
           and snap.text==book.pages[n-1].text and row["layout"]==digest([snap.blocks,snap.geometry])
           and row["visual_review"] is row["academic_acceptance"] is None,"changed_page")
    ranges,lines,seen = {},[],set()
    cursor = 0
    for i,b in enumerate(snap.blocks,1):
        bid,text = b["id"],b["text"]
        a = snap.text.find(text,cursor)
        ensure(bid not in seen and text.strip() and a>=cursor and not snap.text[cursor:a].strip(),"different_block")
        seen.add(bid)
        cursor = a+len(text)
        if bid not in row["blocks"]:
            continue
        item = row["blocks"][bid]
        state = item["observation"]
        ensure(item["parents"] and (state=="unchecked")==(row["witness"] is None),"wrong_state")
        for mid,j in item["parents"].items():
            ref = parents[mid]
            book.verify(ref)
            ensure(type(j) is int and 0<=j<len(ref["segments"]),"bad_part")
            s = ref["segments"][j]
            ensure(s["page_id"]==pid and snap.text[max(a,s["start"]):min(cursor,s["end"])].strip(),
                   "wrong_parent")
        ranges[bid] = (a,cursor,i)
        tags = [OBSERVATIONS[state]]
        count = len({u[0] for u in item["uses"]})
        tags.append(f"{count} 份稿共用" if count>1 else "有引据" if count else "语境")
        same,other = role_difference(item["uses"])
        if same:
            tags.append("同一选段有不同用途")
        if other:
            tags.append("不同选段的用途有别")
        if inputs is not None:
            effect = inputs.affected(pid,n,a,cursor)
            ensure(effect.uses==frozenset(map(tuple,item["uses"])), "different_input_range")
            if effect.same_sentence:
                tags.append(f"另有 {len(effect.same_sentence)} 份引同句别处")
            if effect.context:
                tags.append(f"另有 {len(effect.context)} 份仅见于输入")
        lines.append(f"{i} · {' · '.join(tags)}　{text}")
    ensure(ranges.keys()==row["blocks"].keys() and ranges and not snap.text[cursor:].strip(),"lost_block")
    return ranges,lines


def bindings(view, row, snap, ranges):
    """Compare actual selected subranges with the exact four-part use recorded for each block."""
    actual = defaultdict(set)
    for uid,entry in view.entries.items():
        for part in entry["selected"]:
            ref = part["ref"]
            for s in ref["segments"]:
                if s["page_id"]!=row["page"]:
                    continue
                view.book.verify(ref)
                use = uid,part["role"],ref["id"],part["parent"]["id"]
                for bid,(start,end,ordinal) in ranges.items():
                    if snap.text[max(start,s["start"]):min(end,s["end"])].strip():
                        actual[bid].add(use)
    bound = defaultdict(list)
    for bid,cell in row["blocks"].items():
        ensure([list(t) for t in sorted(actual[bid])]==cell["uses"]
               and all(u[3] in cell["parents"] for u in actual[bid]), "changed_uses")
        for u in actual[bid]:
            bound[u].append(ranges[bid][2])
    ensure(len(bound)==row["uses"] and len({t[0] for t in bound})==row["drafts"],"missing_draft")
    return bound


def page_card(view,row,snap,parents,phrase,title,check,*,inputs=None):
    book,n = view.book,row["number"]
    ranges,lines = page_blocks(book,row,snap,parents,inputs=inputs)
    bound = bindings(view,row,snap,ranges)
    ordered = sorted({u[0] for u in bound},key=lambda uid:(min(min(v) for k,v in bound.items() if k[0]==uid),uid))
    if phrase:
        if phrase.isdecimal():
            if phrase!=str(n):
                return None
        elif phrase not in snap.text and not any(phrase in view.entries[uid]["unit"][field]
              for uid in ordered for field in ("question","statement","scope")):
            return None
    target = page_link(dict(asset=book.source["asset"],rev=book.source["rev"],segments=[dict(page_number=n)]))
    pid = digest([VERSION,book.snapshot,row])
    proofs = {pid:dict(key=pid,edition=book.source["edition"],page=n,url=target,role="打开这一页",
                       voice="按原页核字，再分别核对各稿的发言者、条件和证据作用。",exact="")}
    origins = []
    for uid in ordered:
        check()
        entry = view.entries[uid]
        unit = entry["unit"]
        paths = []
        for part in entry["selected"]:
            ref,role = part["ref"],part["role"]
            loc = bound.get((uid,role,ref["id"],part["parent"]["id"]))
            label = "本页第"+"、".join(map(str,sorted(loc)))+"块" if loc else "同稿另引"
            label += " · "+book_review.ROLES[role]+"（待核）"
            keys = []
            for proof in pieces(book,ref,label):
                key = proof["key"]
                ensure(proofs.setdefault(key,proof)==proof,"conflicting_proof")
                keys.append(key)
            paths.append(dict(id=digest([pid,uid,ref["id"]]),label=label,proofKeys=keys))
        origins.append(dict(id=uid,question=unit["question"],statement=unit["statement"],
                            scope=unit["scope"].strip() or "未写明",paths=paths))
    text = ("块号按本页记录顺序排列。文字差异可能来自识别或校订。"
            "同一句中另引他处、只见于输入的稿件另计。用途均待核，不能据此认定观点冲突。")
    if not ordered:
        text += " 本页只有语境，未被本批稿件直接引用。"
    tally = Counter(cell["observation"] for cell in row["blocks"].values())
    summary = " · ".join(f"{OBSERVATIONS[k]} {tally[k]}" for k in (
        "different","not_aligned","segmentation","unchecked","spaces","same") if tally[k])
    return dict(id=pid,title=f"{title} · PDF 第 {n} 页",
                kind=f"按页核图 · {len(origins)} 份机器稿 · {summary}",
                text=text+"\n\n"+"\n".join(lines),proofs=list(proofs.values()),origins=origins)

def open_pages(user, request, check, limit):
    verify_directory(BASE)
    verify_directory(BASE/"discourse-1")
    selected = sorted(request["editions"])
    manifest = read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    statuses,books = allowed(current_operator(user),manifest,selected)
    snapshot = latest()
    active = compilation(snapshot) if snapshot else None
    ensure(active,"missing_review")
    branch,receipt = active
    state = heads()
    ensure(state[0],"missing_knowledge")
    visible = book_review.active(branch,state[0],artifact(state[0]["checkpoint"]))
    work = current_worklist(branch,state)
    tag,phrase = parse(request.get("query",""))
    stamp = digest([VERSION,state,branch["checkpoint"],str(user.pk),selected,
                    [books[ed] for ed in selected],tag,phrase])
    start,skip = paging.resume(request.get("cursor"),stamp,selected)
    pages = defaultdict(list)
    if work is not None:
        for row in work["pages"]:
            if not tag or tag in flags(row):
                pages[row["revision"]].append(row)
    titles = {str(pk):title for pk,title in Work.objects.filter(
        pk__in=[item["work"] for item in books.values()]).values_list("pk","title")}
    shelf = []
    for ed,item in books.items():
        matched = pages.get(item["rev"],())
        info = (f"本项 {len(matched)} 页 · {sum(p['witness'] is None for p in matched)} 页未比对"
                if work is not None else "等待当前修订的核图清单")
        first = matched[0]["number"] if matched else 1
        shelf.append(dict(id=ed,title=titles[item["work"]],info=info,pilot=bool(matched),url=page_link(
                         dict(asset=item["asset"],rev=item["rev"],segments=[dict(page_number=first)]))))
    blocks,more,cursor = [],False,None
    for pos,ed in enumerate(selected[start:],start):
        check()
        item = books[ed]
        rows = pages.get(item["rev"],())
        if not rows:
            continue
        records = []
        review = reopen(item,statuses,artifact(receipt["books"][ed]),snapshot[1]["index"][ed],
                        visible,check,records)
        parents = {ref["id"]:ref for record in records for ref in record["context"]}
        inputs = InputRanges(review,records,check)
        for i,row in enumerate(rows):
            if (pos==start and i<skip) or (phrase.isdecimal() and str(row["number"])!=phrase):
                continue
            check()
            snap = RevisionPage.objects.get(pk=row["page"],document_revision_id=item["rev"])
            block = page_card(review,row,snap,parents,phrase,titles[item["work"]],check,inputs=inputs)
            if not block:
                continue
            if len(blocks)==limit:
                more=True
                break
            blocks.append(block)
            cursor = paging.cursor(stamp,ed,i)
        del records,review,parents,inputs
        if more:
            break
    ensure(latest()==snapshot and compilation(snapshot)==(branch,receipt) and heads()==state,"changed_reading")
    ensure(allowed(current_operator(user),manifest,selected)==(statuses,books),"changed_scope")
    check(True)
    if work is None:
        message = "当前编纂进度还没有配套的核图清单。请先更新原页定位和清单。"
    elif not selected:
        message = "选一版或两版。按本页使用原文的稿件数排序，展开每一稿查其他引据。"
    elif not blocks:
        message = "所选版本在当前筛选下没有匹配的扫描页。"
    else:
        message = f"本批 {len(blocks)} 页。点原页核图，展开机器稿核查引据。未确认文字、归属或论证。"
    return dict(shelf=sorted(shelf,key=lambda r:(not r["pilot"],r["title"],r["id"])),
                hits=[],blocks=blocks,cursor=cursor if more else None,stamp=stamp,message=message)
