"""Private continuous reading pilot. Never serve a saved summary without reopening its source."""
from catalog.models import Work
from catalog.services.academic_reading import authorized_volume, digest, ensure
from catalog.services.academic_wiki import page_link
from catalog.services.retrieval import chapter_graph as cg, chapter_map as cm
from reading.research import access_for, citation_reader
from blind_review import BASE, read, current_scope, verify_directory
from context_desk import access, artifact, guard

SEAL = "07692eac56191c8f6d20fd295a383c36bba3ff84bf0607be282283de971d420a"
ROLES = {"supports":"依据", "qualifies":"限定", "opposes":"异议"}


def recover(book, plan, manifest, check):
    ensure(book.snapshot==manifest["snapshot"] and book.source==manifest["source"], "changed_source")
    row = artifact(*manifest["plan"])
    atlas = cm.intervals(book,plan,row,check)
    atlas["pointers"] = list(cm.pointers(book,atlas,check))
    ensure(digest(atlas)==manifest["atlas"], "changed_intervals")
    i = next(j for j,r in enumerate(atlas["runs"]) if r["group"]==manifest["group"])
    left, right = atlas["runs"][i:i+2]
    receipts = dict(manifest["responses"])
    ensure(len(receipts)==len(manifest["responses"]), "duplicate_receipt")
    def fetch(k):
        check()
        ensure(k in receipts, "unsealed_answer")
        return artifact(k,receipts[k])
    model = manifest["model"]
    labels, drafts = cg.reread(book,plan,row,left,model,fetch,check)
    reviews = cg.assessments(book,plan,row,model,labels,drafts,fetch,check)
    graph, proofs = cg.build(book,plan,atlas,left,right,labels,drafts,reviews=reviews)
    ensure(digest(graph.nodes)==manifest["graph"], "changed_dependencies")
    return graph, proofs, labels, drafts, reviews


def render(book, plan, title, snapshot):
    graph, proofs, labels, drafts, reviews = snapshot
    edition = book.source["edition"]
    def proof(k, role, voice):
        ref = proofs[k]
        text, = book.verify(ref)
        return dict(key=k,url=page_link(ref),exact=text,role=role,voice=voice,
                    page=ref["segments"][0]["page_number"],edition=edition)
    summary, = graph.collection(kind="chapter_review")
    edges = [proof(k,role,"登记章题") for k,role in zip(summary["refs"],("起点","下章起点"),strict=True)]
    gaps = "、".join(map(str,summary["gaps"]))
    item = dict(id=edition,title=title,info="按章核读 · "+edges[0]["exact"],url=edges[0]["url"])
    blocks = [dict(id=summary["id"],title=title+" · "+edges[0]["exact"],kind="按登记章题划分 · 未审核",
                   text=(f"PDF 第 {gaps} 页没有可检索文字，需回看图像。" if gaps else "")+
                        "下章标题只作边界。初读异常，改用两种选项顺序复核。机器拟问和释义未纳入正式检索。",
                   proofs=edges)]
    for link in graph.collection(kind="chapter_pointer"):
        sentence, _, target = link["refs"]
        blocks.append(dict(id=link["id"],title="回读"+link["marker"],kind="原句提到章号 · 去向待核",
                           text="需辨别是否指向本书。同一章号不能说明赞同或思想承继。",
                           proofs=[proof(sentence,"原句","出现章号"),proof(target,"可能去向","登记章题")]))
    for ordinal, (i, slots) in enumerate(labels.items(), 1):
        review, draft = reviews[i], drafts[i]
        unit = draft.get("unit")
        roles = {r["ref"]["id"]:ROLES[r["role"]] for r in (unit or {}).get("evidence",[])}
        revisit = {p["id"] for p in draft.get("followup",[])}
        brief = ["机器拟问　"+review["question"],"待核释义　"+review["statement"],
                 "初判声音　"+review["voice"]+" · "+review["stance"],
                 "适用范围　"+(review["scope"] or "未单列"),
                 "待查　"+(unit["check"] if unit else draft["reason"]),
                 "分句复核　"+review["coverage"]+" · "+(review["concern"] or "需核完整语境")]
        chosen = {r["ref"]["id"]:"复核"+ROLES[r["role"]] for r in review["selected"]}
        details = []
        for n,s in enumerate(slots,1):
            k = s["ref"]["id"]
            hints = [roles.get(k),chosen.pop(k,None),"补看限定或异议" if k in revisit else ""]
            caption = ("意见分歧　"+" / ".join(s["roles"]) if s["conflict"] else "两轮同判　"+s["roles"][0])
            details.append(proof(k, f"句段 {n}　"+" · ".join(filter(None,hints)), caption))
        details.extend(proof(k,v,"局部分句 · 仍需核对") for k,v in chosen.items())
        blocks.append(dict(id=review["id"],title=f"第 {ordinal} 段 · {review['kind']}",
                           kind="待补读 · "+("初读有出处" if unit else "初读出处有冲突"),
                           text="\n".join(brief),proofs=details))
    return item,blocks


def open_chapter(user,request):
    access(user)
    check = guard()
    check(True)
    verify_directory(BASE)
    verify_directory(BASE/"discourse-1")
    manifest = read("discourse-1/chapter-review.json",SEAL)
    source = manifest["source"]
    text = request.get("query","")
    selected = request.get("editions",[])
    ensure(manifest["status"]=="review_only" and request.get("section")=="chapter" and
           request.get("discourse") is True and type(text) is str and len(text)<=500 and
           selected in ([],[source["edition"]]) and
           not set(request)-{"op","discourse","section","editions","query"}, "out_of_scope")
    statuses = access_for(citation_reader(user))
    book = authorized_volume(source,statuses,check)
    plan = book.plan(check,780)
    snapshot = recover(book,plan,manifest,check)
    title = Work.objects.values_list("title",flat=True).get(pk=source["work"])
    item, blocks = render(book,plan,title,snapshot)
    found = [b for b in blocks if not text.strip() or any(text.strip() in p["exact"] for p in b["proofs"])]
    access(user)
    current_scope({source["edition"]:source["revision"]},access_for(citation_reader(user)))
    check(True)
    stats = manifest["stats"]
    return dict(shelf=[item],hits=[],blocks=found,stamp=SEAL,
                message=f"单章试读 · {stats['sentence']} 个句段，换序后 {stats['conflicts']} 处分歧。"
                        f"仅按原文筛选，显示 {len(found)} 组。全部待审。")
