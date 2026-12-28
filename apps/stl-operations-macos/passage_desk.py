"""Open authorized report evidence in the existing research desk. No model calls or public lookup."""
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from django.contrib.auth import get_user_model
from catalog.models import Work
from catalog.services.academic_links import MentionIndex, vocabulary
from catalog.services.academic_reading import authorized_volume,digest,ensure
from catalog.services.academic_wiki import page_link
from catalog.services.retrieval import reported_passages as rp, report_origin as origin, report_book as review
from catalog.services.retrieval import report_introduction as intro
from blind_review import BASE,read,verify_directory
from chapter_catalog import allowed,MANIFEST
from context_desk import access,artifact,guard,LABELS
from continuous_desk import AUDIT,pieces,describe


REPORTS = "c8a992645aaf8cb8d2816fdd07f0d52d3ebe7f24e6bcf57ad966824c90264f1c"
SELECTION = "584b2faa6289ab1ddb002560b772d8256e3c4616482064ec71811cf98211f409"
READINGS = "00d880ba829c25d76a7aa57c2a9b0d11dfe8b84b75bde416299ee7ff9427a8a7"
INTRO = "72963c9e2e440c6465c01b65c3f23ccc4276adbad242e0678dc148515fe68398"
LIMIT = 12
WHO = dict(person_form="词表姓名",literal_role="称谓或代词",ambiguous_name="重名待辨",predicate_only="无明示姓名匹配")
FIELD = dict(actor="发言者",work="被引作品",condition="限定",response="后文回应")
LEAD = dict(title="所提书名，出处待核",subject="可能的主语片段",recipient="可能的听者片段",introduction="发言提示语")
STATES = dict(empty="未摘出",absent="不能逐字定位",multiple="有多个位置",unique="找到一处原词")
FLAGS = dict(multiple_frames="两端均有说话提示",unknown_speaker="须查引入语",
             ambiguous_name="姓名有歧义",no_words="检查原文")
AGREEMENT = dict(not_located="发言者尚未定位",wrong_side="与提示动词的顺序冲突",
                 same_form="两种方法指向同处字词",context_only="仅在上下文中找到，须核对是否为发言者")


def load_report():
    verify_directory(BASE)
    verify_directory(BASE/"reporting-1")
    data = read("reporting-1/passages.json",REPORTS)
    ensure(data["version"]==rp.VERSION and data["code"]==sha256(Path(rp.__file__).read_bytes()).hexdigest()
           and data["prior"]==AUDIT and data["state"]=="unreviewed" and data["atlas"]==MANIFEST,
           "changed_sources")
    return data


def boundaries(book,plan,run,rows,seal,check):
    progress = load_report()["pilot"][book.source["edition"]]
    audit = rp.marks.audit(book,plan,run,check)
    ensure(audit["id"]==seal["quote_id"],"changed_markers")
    states = rp.line_scopes(rows,audit)
    ensure(digest(states)==progress["states"] and rp.risk_counts(rows,states)==progress["counts"],
           "changed_lines")
    return states


def block(book,title,r,context,trial):
    proofs = []
    def add(ref,label):
        if ref:
            proofs.extend(pieces(book,ref,label))
    add(context["before"],"前文")
    lead = intro.inspect(book,r,context)
    for i,field in enumerate(lead["fields"],1):
        add(field["ref"],f"{i} · "+LEAD[field["kind"]])
    for frame in r["frames"]:
        side = "引语前" if frame["side"]=="before" else "引语后"
        add(frame["speaker"],side+" · "+WHO[frame["category"]])
        add(frame["reporting"],side+" · 提示动词")
    add(context["quote"],"引文范围")
    for i,signal in enumerate(r["signals"],1):
        role = "随后回应线索" if signal["kind"]=="following" else "引文内 · "+LABELS[signal["kind"]]
        add(signal["clause"],f"{i} · {role}")
    add(context["after"],"后文")
    details = [FLAGS.get(k,describe([k])) for k in r["flags"]]
    kind = " / ".join(WHO[f["category"]] for f in r["frames"])
    if trial:
        details.append("机器抽查 · "+AGREEMENT[trial["agreement"]]+"。角色推测为"+trial["suggested_role"]+"，待核。")
        details.append("  ".join(FIELD[k]+" "+STATES[trial["status"][k]] for k in FIELD))
        for k,p in trial["refs"].items():
            add(p,"机器摘录 · "+FIELD[k])
    return dict(id=r["id"],title=title+" · PDF "+str(r["opening"]["segments"][0]["page_number"]),
                kind=kind+" · 未确认归属",text="\n".join(details) or "须核对说话者与上下文",
                proofs=proofs)


BACKLINKS = "596dd790ee6842391ffb99fef3b01d8e58d8dd62748edbb678491e4569646575"
POSITION = dict(inside="原词或论述在引语内",partial="论述与引语部分重叠",outside_focus="只在相关语境相交")


def related_index():
    import proof_desk
    from catalog.services.retrieval import report_backlinks as links
    plan = read("reporting-1/backlinks.json",BACKLINKS)
    wiki = artifact(plan["wiki"])
    terms = artifact(wiki["wording"])
    ep = proof_desk.ep
    ensure(plan["quotes"]==REPORTS and plan["state"]=="review_only" and
           plan["scope"]==wiki["scope"]==terms["scope"] and wiki["state"]=="internal_only" and
           plan["code"][:-1]==[proof_desk.code(m) for m in
                              (ep,ep.wording,ep.wording.speech,ep.wording.context_names,proof_desk.witness,links)],
           "changed_backlinks")
    return plan["books"],wiki["books"],terms["books"]


def related_notes(index,book,reports,check):
    """Use sealed IDs to skip unrelated volumes. Reopen each dependency before displaying a hit."""
    import proof_desk
    from catalog.services.academic_reading import Volume
    from catalog.services.retrieval import report_backlinks as links, report_margin
    ed=book.source["edition"]
    def get(table):
        row=table[ed]
        return artifact(row["key"],row["body"])
    plan,wiki,terms=index
    expected={e["id"]:e for e in plan[ed]["edges"]}
    pack=get(wiki)
    rows=get(terms)["rows"]
    ensure(plan[ed]["snapshot"]==book.snapshot and all(book.source[k]==v for k,v in pack["source"].items()),
           "different_draft")
    raw=Volume(pack["source"],book.pages,[])
    keys=sorted(pack["anchors"])
    locs={}
    for j in range(0,len(keys),64):
        check()
        locs.update(proof_desk.current_source_locators([dict(anchor_id=k) for k in keys[j:j+64]],
                                                      [book.source["access"]]))
    projection=proof_desk.witness.PageProjection(pack,rows,raw,locs,check)
    graph=links.review_graph(book,lambda off:projection,reports,check,check)
    extended=report_margin.supplement(book,graph,projection,reports)
    addenda={v["parents"][0]:v for v in extended.collection(kind="context_supplement")}
    by_id={}
    for edge in graph.collection(kind="quotation_review"):
        ensure(expected.get(edge["id"])==edge,"changed_overlap")
        old,new=edge["parents"]
        rid=graph.nodes[new]["about"]
        draft=projection.draft(old)
        roles=draft["sources"][draft["focus"]]["roles"]
        by_id.setdefault(rid,[]).append((edge,roles,addenda.get(edge["id"])))
    return by_id


def with_drafts(item,notes,book):
    for number,(edge,roles,addition) in enumerate(notes,1):
        label=f"草稿 {number} · "
        boundary="语境含完整引语" if edge["complete_context"] else "语境未含完整引语，须回看两端"
        item["text"]+="\n"+label+POSITION[edge["position"]]+" · "+boundary
        for k,title in (("context","原有语境"),(edge["focus"],"原词" if edge["focus"]=="term" else "原有论述范围")):
            ref=book.evidence(roles[k]["spans"])
            ensure(roles[k]["evidence"]==ref["id"] and book.verify(ref)==roles[k]["segments"],"changed_proof")
            item["proofs"].extend(pieces(book,ref,label+title))
        if addition:
            sides=dict(before="摘录之前",after="摘录之后",between="摘录间隙")
            item["text"]+=f'。配对范围有 {addition["omitted"]} 个字符未收入该段语境。'
            if "check_straight_pair" in addition["flags"]:
                item["text"]+=" 直引号跨页，先核两端是否属于同一段引语。"
            if addition["extra"]:
                cues=list(dict.fromkeys(LABELS[v["kind"]] for v in addition["extra"]))
                item["text"]+=" 补读处有文字提示，须查"+ "、".join(cues)+"。"
            for j,part in enumerate(addition["missing"],1):
                label=f"补读 {number}.{j} · "+sides[part["side"]]
                item["proofs"].extend(pieces(book,part["ref"],label))
    return item


def scan(books,eds,statuses,manifest,study,plan,receipts,titles,check,query,speaker,sampled,identity,offset,index):
    first,skip = review.resume(offset,identity,eds)
    blocks,last = [],None
    for ed in eds[first:]:
        check()
        if index and not index[0][ed]["edges"]:
            skip=0
            continue
        meta = manifest[ed]
        info = study["entries"][ed]
        chosen,expected,handle = plan["books"][ed]
        data = artifact(*info["receipt"])
        book = authorized_volume(books[ed],statuses,check)
        ensure(book.source==meta["source"] and book.snapshot==info["snapshot"]==data["snapshot"]
               and data["atlas"]==meta["atlas"] and data["version"]==rp.VERSION,"different_volume")
        reports=data["reports"]
        notes=related_notes(index,book,reports,check) if index else {}
        ensure(skip<=len(reports) and sum(r["id"]==chosen for r in reports)==1,"report_missing")
        picked = []
        more = False
        for i,row in review.selected(book,reports,query,speaker,check,target=chosen if sampled else None):
            if i<skip or (index and row["id"] not in notes):
                continue
            if len(blocks)+len(picked)==LIMIT:
                if not picked:
                    return blocks,last
                more = True
                break
            picked.append(row)
            last = review.cursor(identity,ed,i)
        skip=0
        if not picked:
            continue
        atlas = artifact(meta["atlas"])
        graph = rp.graph(book,picked)
        ensure(len(graph.nodes)==len(picked)*2 and not graph.collection(kind="reading_lead"),"report_graph")
        for r,context in origin.contexts(book,book.plan(check,780),atlas,picked,check):
            check()
            trial=None
            if r["id"]==chosen:
                stamp,result = receipts["entries"][ed]
                answer = artifact(handle,stamp)
                ensure(digest(context)==expected,"changed_context")
                trial=origin.bind(book,r,context,plan["model"],answer)
                ensure(digest(trial)==result and
                       trial["id"] in review.review_graph(book,r,context,trial).nodes,"changed_reply")
            item=block(book,titles[book.source["work"]],r,context,trial)
            blocks.append(with_drafts(item,notes.get(r["id"],()),book))
        if more:
            return blocks,last
    return blocks,None


def open_passages(user,request):
    access(user)
    check = guard()
    check(True)
    selected = request.get("editions")
    linked = request.get("linked",False)
    query,speaker,sampled = request.get("query",""),request.get("speaker",""),request.get("sampled",False)
    ensure(request.get("section")=="continuous" and request.get("discourse") is True and
           request.get("view")=="passages" and type(selected) is list and len(selected)<=2 and
           all(type(v) is str for v in selected) and len(selected)==len(set(selected)) and
           type(query) is str and len(query)<=500 and type(speaker) is str and len(speaker)<=100 and
           "\x00" not in query+speaker and type(sampled) is bool and not set(request)-{
               "op","section","discourse","view","editions","query","speaker","sampled","linked","cursor"} and
           type(linked) is bool and not (linked and sampled),"bad_request")
    query,speaker = query.strip(),speaker.strip()
    study=load_report()
    plan=read("reporting-1/selection.json",SELECTION)
    receipts=read("reporting-1/readings.json",READINGS)
    introductions=read("reporting-1/introductions.json",INTRO)
    ensure(introductions["results"]==READINGS and introductions["state"]=="review_only" and
           introductions["code"]==sha256(Path(intro.__file__).read_bytes()).hexdigest(),"changed_introduction")
    ensure(plan["quotes"]==REPORTS and plan["protocol"]==sha256(Path(origin.__file__).read_bytes()).hexdigest()
           and receipts["plan"]==SELECTION and receipts["approved"] is False,"changed_review")
    verify_directory(BASE/"discourse-1")
    manifest = read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    statuses,books = allowed(user,manifest,selected)
    works={v["source"]["work"] for v in manifest.values()}
    def check_terms():
        ensure(MentionIndex(vocabulary(works)).fingerprint==study["lexicon"],"lexicon_changed")
    check_terms()
    eds=sorted(selected or books.keys())
    titles={str(k):t for k,t in Work.objects.filter(pk__in=[b["work"] for b in books.values()])
            .values_list("pk","title")}
    pilot=set(study["pilot"])
    shelf=[]
    for ed,item in books.items():
        url = page_link(dict(asset=str(UUID(item["asset"])),rev=str(UUID(item["rev"])),segments=[dict(page_number=1)]))
        shelf.append(dict(id=ed,title=titles[item["work"]],info="版本 "+ed[:8],url=url,pilot=ed in pilot))
    identity=digest([REPORTS,READINGS,INTRO,str(user.pk),[books[k] for k in eds],query,speaker,sampled,
                     BACKLINKS if linked else None])
    cursor=request.get("cursor")
    if not (selected or query or speaker or sampled or linked):
        ensure(cursor is None,"orphan_cursor")
        blocks,next_page=[],None
        message="选一版或两版，或输入引文内的原词查全馆。归属抽查每版一处。关联草稿可核对原有摘录与完整引语。"
    else:
        blocks,next_page=scan(books,eds,statuses,manifest,study,plan,receipts,titles,check,
                              query,speaker,sampled,identity,cursor,related_index() if linked else None)
        message=(f"范围 {len(eds)} 版。本批 {len(blocks)} 处。只查配对引号及发言提示，"
                 "人物栏限动词旁的原文写法。模型摘录不参与筛选。")
        message+= "还有下一批。" if next_page else "本次范围已查完。"
        if linked:
            message+=" 仅列与本批草稿有原文交集的引语。位置相交不能确定发言者。"
    fresh=get_user_model().objects.filter(pk=user.pk,is_active=True).first()
    if fresh is None:
        raise PermissionError
    check_terms()
    ensure(allowed(fresh,manifest,selected)==(statuses,books),"changed_scope")
    check(True)
    return dict(shelf=sorted(shelf,key=lambda b:(b["title"],b["id"])),blocks=blocks,hits=[],
                message=message,stamp=identity,cursor=next_page)
