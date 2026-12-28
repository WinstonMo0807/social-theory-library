"""Review the exact span of one speech act inside an authorized revision."""
from hashlib import sha256
from pathlib import Path

from catalog.models import Work
from catalog.services.academic_reading import authorized_volume, digest, ensure
from catalog.services.academic_wiki import page_link
from catalog.services.retrieval import attribution_scope as scope, report_book as paging
from catalog.services.retrieval import quote_continuation as continuation
from catalog.services.academic_links import MentionIndex, vocabulary
from blind_review import BASE, read, verify_directory
from chapter_catalog import MANIFEST, allowed, current_operator
from context_desk import artifact, guard, MANIFEST as CONTEXT
from continuous_desk import pieces
from ordered_desk import SHELF

CATALOG="a14efb3d5f334a56d084943f92e9236c9cdd844a901d3c9ca9a24f8c6be88c35"
CONTINUED="4fa801fd0b482649ea7d72bb15a0507719b6d6dd3773dcc96ac993dd0a646527"
CONTINUATION_FILTERS={"continued":"saved","continued_actor":"actor","continued_condition":"condition"}
QUOTED=dict(before="引号前的原文",actor="主语片段",title="前置称谓",honorific="后置称谓",
            recipient="听者线索",denial="发言行为的否定",verb="发言或回应动词",passage="跨句引语",
            condition="引号内限定提示",objection="引号内异议提示",negation="引号内否定提示",
            revision="引号内修正提示",note="引号内注释提示",after="引号后的原文")
LIMIT=12
ROLES=dict(verb="发言或回应动词",words="所述内容",actor="主语片段",title="前置称谓",honorific="后置称谓",
           denial="发言行为的否定",recipient="听者线索",negation="内容中的否定提示",condition="限定提示",
           objection="异议提示",revision="修正提示")
ACTORS=dict(lexicon="词表姓名写法",named="称谓相邻的可能姓名",subject="可能主语",role="角色或代词",
            ambiguous="词表有歧义",missing="未提取出主语")
MODES=dict(quoted="引语线索",reported="转述线索",reply="回应线索")


def load():
    verify_directory(BASE/"voice-scope-1")
    index=read("voice-scope-1/shelf.json",CATALOG)
    modules=(scope,scope.intro,scope.reports,scope.reports.marks,scope.transitions,scope.notes)
    ensure(index["state"]=="private_locations" and index["shelf"]==SHELF and
           index["code"]==[sha256(Path(m.__file__).read_bytes()).hexdigest() for m in modules],"changed_rules")
    guide=artifact(CONTEXT)
    works={v["work"] for v in guide["books"].values()}
    names=MentionIndex(vocabulary(works))
    ensure(names.fingerprint==guide["lexicon"]==index["lexicon"],"changed_names")
    return index,scope.Forms(names),works


def sources(book,manifest,index,forms):
    ed=book.source["edition"]
    entry=index["books"][ed]
    table=artifact(*entry["table"])
    atlas=artifact(manifest[ed]["atlas"])
    ensure(table["counts"]==entry["counts"] and entry["snapshot"]==book.snapshot,"wrong_edition")
    scope.check_table(book,atlas,table,forms)
    return atlas,table


def summarize(frame):
    details=[ACTORS[frame["kind"]]+"，归属待核。"]
    issues=set(frame["issues"])
    if "denied" in issues:
        details.append("原文含发言行为的否定，不应据此归给当事人。")
    if issues.intersection(scope.DANGER|{"inside_quote","embedded","open_quote","unclear_end"}):
        details.append("需核对嵌套、引号和上下文边界。")
    if "outside_response" in issues:
        details.append("请另查所回应的上文。")
    if "unclear_recipient" in issues:
        details.append("未能分清听者和发言内容。")
    if frame["mode"]=="reply":
        details.append("回应人和原论点的提出者须分开核对。")
    return " ".join(details)


def render(book,title,ref,frame,forms):
    uid=scope.record_id(book,ref,frame)
    graph=scope.graph(book,[(ref,frame)],forms)
    ensure(uid in graph.nodes and len(graph.collection(kind="wiki_block"))==1,"withheld")
    proofs=[]
    fields=scope.parts(book,ref,frame)
    for k in ("actor","title","honorific","recipient","denial","verb","words",
              "condition","negation","objection","revision"):
        if k in fields:
            proofs.extend(pieces(book,fields[k],ROLES[k]))
    proofs.extend(pieces(book,ref,"完整原句"))
    return dict(id=uid,title=title,kind=MODES[frame["mode"]]+" · 非正式判断",
                text=summarize(frame),proofs=proofs)


def continuation_index(index):
    verify_directory(BASE/"continuation-1")
    data=read("continuation-1/shelf.json",CONTINUED)
    files=[sha256(Path(m.__file__).read_bytes()).hexdigest() for m in (continuation,scope.reports.cues)]
    ensure(data["shelf"]==SHELF and data["state"]=="private_locations" and
           data["lexicon"]==index["lexicon"] and data["books"].keys()==index["books"].keys() and
           data["code"]==files+index["code"],"stale_continuations")
    return data


def continued_source(book,manifest,extra,forms,check):
    ed=book.source["edition"]
    entry=extra["books"][ed]
    atlas=artifact(manifest[ed]["atlas"])
    table=artifact(*entry["table"])
    ensure(table["counts"]==entry["counts"] and entry["snapshot"]==book.snapshot,"wrong_edition")
    return book,atlas,table,forms,check


def explain(node,fields):
    flags=set(node["flags"])
    msg=["引号两端已定位，发言归属待核。引号外的叙述或评论须另辨来源。"]
    size=len(fields["passage"]["segments"])
    if size>20:
        msg.append(f"跨度异常，共 {size} 页。可能错配引号，请先核起止页，勿作整段引述。")
    if "denied" in flags:
        msg.append("发言行为可能被否定。")
    if "nested" in flags or "damaged" in flags or "straight" in flags:
        msg.append("请检查嵌套、引号方向或破损边界。")
    if "hypothetical" in flags:
        msg.append("可能是假设性的转述。")
    if not node["actor_searchable"]:
        msg.append("未能唯一确定引入语的主语，不按姓名或称谓匹配。")
    return " ".join(msg)


def render_continued(book,title,node,fields):
    graph=continuation.graph(book,[(node,fields)])
    ensure(node["id"] in graph.nodes and len(graph.collection(kind="wiki_block"))==1,"withdrawn")
    proofs=[p for key,label in QUOTED.items() if key in fields for p in pieces(book,fields[key],label)]
    return dict(id=node["id"],title=title,kind="跨句引语 · 非正式判断",proofs=proofs,text=explain(node,fields))


def open_turns(user,request):
    user=current_operator(user)
    check=guard()
    check(True)
    selected=request.get("editions")
    query=request.get("query","")
    actor=request.get("speaker","")
    category=request.get("category","all")
    ensure(request.get("discourse") is True and request.get("section")=="turns" and
           type(selected) is list and len(selected)<=2 and all(type(x) is str for x in selected) and
           len(selected)==len(set(selected)) and type(category) is str and
           (category in scope.CATEGORIES|{"focus"} or category in CONTINUATION_FILTERS) and
           type(query) is str and len(query)<=500 and type(actor) is str and len(actor)<=100 and
           "\x00" not in actor+query and
           not set(request)-{"op","discourse","section","editions","query","speaker","category","cursor"},"request")
    actor,query=actor.strip(),query.strip()
    manifest=read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    statuses,books=allowed(user,manifest,selected)
    index,forms,works=load()
    ensure(index["books"].keys()==manifest.keys(),"wrong_shelf")
    extra=continuation_index(index) if category in CONTINUATION_FILTERS else None
    titles={str(k):v for k,v in Work.objects.filter(pk__in=[x["work"] for x in books.values()])
            .values_list("pk","title")}
    def item(ed):
        book=books[ed]
        link=page_link(dict(asset=book["asset"],rev=book["rev"],segments=[dict(page_number=1)]))
        counts=index["books"][ed]["counts"]
        n=(counts.get("name",0)+counts.get("role",0) if category=="focus" else counts.get(category,0))
        if extra:
            n=extra["books"][ed]["counts"].get(CONTINUATION_FILTERS[category],0)
        return dict(id=ed,title=titles[book["work"]],url=link,info=f"本类 {n} 处 · 筛词前")
    shelf=sorted((item(e) for e in books),key=lambda b:(b["title"],b["id"]))
    eds=sorted(selected)
    stamp=digest([CATALOG,str(user.pk),[books[e] for e in eds],category,actor,query])
    if extra:
        stamp=digest([stamp,CONTINUED])
    first,skip=paging.resume(request.get("cursor"),stamp,eds)
    blocks,last,more=[],None,False
    for ed in eds[first:]:
        check()
        book=authorized_volume(books[ed],statuses,check)
        span=0
        if extra:
            args=continued_source(book,manifest,extra,forms,check)
            hits=continuation.selected(*args,actor=actor,query=query)
            if category=="continued_actor":
                hits=((n,f) for n,f in hits if n["actor_searchable"])
            elif category=="continued_condition":
                hits=((n,f) for n,f in hits if "condition" in f)
        else:
            atlas,table=sources(book,manifest,index,forms)
            hits=scope.selected(book,atlas,table,forms,check,"all" if category=="focus" else category,actor,query)
            if category=="focus":
                hits=((r,t) for r,t in hits if {"name","role"}.intersection(scope.categories(t)))
        for i,(ref,frame) in enumerate(hits):
            span+=1
            if i<skip:
                continue
            if len(blocks)>=LIMIT:
                more=True
                break
            title=titles[books[ed]["work"]]
            blocks.append(render_continued(book,title,ref,frame) if extra else render(book,title,ref,frame,forms))
            last=paging.cursor(stamp,ed,i)
        ensure(skip<=span,"bad_cursor")
        if more:
            break
        skip=0
    ensure(allowed(current_operator(user),manifest,selected)==(statuses,books)
           and MentionIndex(vocabulary(works)).fingerprint==forms.lexicon,"access_changed")
    check(True)
    if not eds:
        message="选一版或两版核对发言和回应。"
    else:
        message=f"本批 {len(blocks)} 处。仅查能辨出发言动词和所述内容的原句，未匹配时可继续查全文。"
        if extra:
            message=f"本批 {len(blocks)} 处。只在配对引号内匹配原词，称谓限于引入语中可辨认的主语。未配对内容请查全文。"
        if more:
            message+="还有下一批。"
    if category=="focus":
        message+=" 当前仅列有姓名、角色或代词线索且边界较清楚的发言。切至“全部”可看其他位置。"
    return dict(shelf=shelf,stamp=stamp,hits=[],blocks=blocks,message=message,cursor=last if more else None)

def for_questions(book,entries,check):
    """Find clauses by exact parent identity. Do not rely on the model's proposed speaker."""
    index,forms,works=load()
    manifest=read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    atlas,table=sources(book,manifest,index,forms)
    by_id={r[3]:r for r in table["rows"]}
    args=continued_source(book,manifest,continuation_index(index),forms,check)
    quoted={}
    found={}
    for entry in entries:
        check()
        for p in entry["decision"]["proofs"]:
            clip=p["ref"]
            if clip["id"] not in quoted:
                quoted[clip["id"]]=list(continuation.selected(*args,clip=clip))
            uid=p["parent"]["id"]
            if uid not in by_id or uid in found:
                continue
            parent,frames=scope.materialize(book,atlas,by_id[uid],forms)
            ensure(parent==p["parent"],"question_source")
            found[uid]=frames
    ensure(MentionIndex(vocabulary(works)).fingerprint==forms.lexicon,"lexicon_changed")
    return found,quoted


def local_evidence(book,p,found):
    parent=p["parent"]
    for frame in found.get(parent["id"],()):
        route=scope.clip_relation(book,parent,p["ref"],frame)
        if route=="elsewhere":
            continue
        how=dict(inside="在所述内容中",includes="还含外部文字",partial="仅部分重合")
        yield how[route],frame,scope.parts(book,parent,frame)


# A new set reuses the existing private first-reading contract. No computed field is sent before saving.
READINGS="91464108714bb5ba120a97b9913312fb5c8c454d2bf53e9a91c6d59b8cde77ce"


def _named(text,word):
    ensure(type(word) is str and 1<len(word)<=48 and word==word.strip() and
           any(c.isalpha() for c in word) and not any(c in word for c in "\n\r\x00"),"name")
    start=text.find(word)
    ensure(start>=0 and text.find(word,start+1)<0,"not_unique")
    return "range-"+str(start)+"-"+str(start+len(word))


def _before(data,text):
    # Persist the location, not the operator's free text. Never take a range from the request.
    ensure(type(data) is dict and type(data.get("speaker")) is str and
           data["speaker"] in {"literal","0","unresolved"},"speaker")
    result=dict(data)
    if result["speaker"]=="literal":
        result["speaker"]=_named(text,result.pop("literal",None))
    return result


def _read_name(data,text):
    word=data["speaker"]
    if word in {"0","unresolved"}:
        return ""
    tag,a,b=word.split("-")
    ensure(tag=="range" and a.isdigit() and b.isdigit(),"wrong_name")
    name=text[int(a):int(b)]
    ensure(_named(text,name)==word,"source_changed")
    return name


def first_reading(user,request):
    from catalog.services.retrieval import source_reading as sr
    from compilation_status import last
    import context_desk as ctx
    import voice_review as review
    check=guard()
    check(True)
    user=current_operator(user)
    ensure(request.get("voiceSample") is True and request.get("scopeReview") is True and
           not set(request)-{"op","voiceSample","scopeReview","index","decision"},"mode")
    manifest=read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    statuses,books=allowed(user,manifest,[])
    index,forms,works=load()
    schedule=read("voice-scope-1/readings.json",READINGS)
    ensure(schedule["source"]==CATALOG and schedule["state"]=="individual_only"
           and schedule["labels"]==sha256(Path(sr.__file__).read_bytes()).hexdigest(),"stale")
    visible=[(n,s) for n,s in enumerate(schedule["samples"]) if s["edition"] in books]
    ids,done=review.progress(visible,user.pk,READINGS)
    position=request.get("index",review.next_position(len(ids),done,-1) or 0)
    ensure(type(position) is int and 0<=position<len(visible),"index")
    sample=visible[position][1]
    ed=sample["edition"]
    uid=ids[position]
    item=books[ed]
    book=authorized_volume(item,statuses,check)
    proof=book.evidence(sample["spans"])
    text,=book.verify(proof)
    ensure(book.snapshot==sample["snapshot"] and proof["id"]==sample["proof"],"revision")
    page=book.pages[sample["page"]-1]
    seg,=proof["segments"]
    ensure(page.key==seg["page_id"],"moved")
    packet,shape=sr.prepare(book,proof,[])
    target=ctx.page_only(user,item,ctx.RevisionPage.objects.get(pk=page.key),seg["start"],seg["end"])
    title=Work.objects.values_list("title",flat=True).get(pk=item["work"])
    available=[-1,*shape["properties"]["limit"]["enum"]]
    def fresh():
        check(True)
        ensure(allowed(current_operator(user),manifest,[])==(statuses,books) and
               MentionIndex(vocabulary(works)).fingerprint==forms.lexicon,"access_changed")
    def checked(data):
        name=_read_name(data,text)
        return review.decision(uid,data,available,[data["speaker"]] if name else [],READINGS)
    path=BASE/("voice-first-"+uid+".jsonl")
    prior=last(path)
    if prior:
        verify=checked({k:prior[k] for k in ("id","seconds","speaker","page","limit",*review.LABELS)})
        ensure(verify==prior,"stale_decision")
    save=None
    if "decision" in request:
        ensure("index" in request,"position")
        value=checked(_before(request["decision"],text))
        ensure(not prior or prior==value,"already_saved")
        if not prior:
            save=value
            prior=value
    result=None
    labels={}
    if prior:
        done.add(position)
        name=_read_name(prior,text)
        labels={k:prior[k] for k in (*review.LABELS,"speaker")}
        if name:
            labels.update(speaker="literal",literal=name)
        atlas,table=sources(book,manifest,index,forms)
        entries=[r for r in table["rows"] if r[3]==proof["id"]]
        if not entries:
            ensure(sample["group"]=="unmarked","location_disappeared")
            result=["规则未检出完整的发言结构。请保留独立判断，未检出也可能是漏检。"]
        else:
            ensure(len(entries)==1,"duplicate")
            ref,frames=scope.materialize(book,atlas,entries[0],forms)
            ensure(ref==proof and len(frames)==1,"other_source")
            frame=frames[0]
            fields=scope.parts(book,ref,frame)
            result=[summarize(frame)]
            for k,v in fields.items():
                result.append(ROLES[k]+" · "+"".join(book.verify(v)))
            actual="".join(book.verify(fields["actor"])) if "actor" in fields else ""
            if name and actual:
                result.append("主语片段与手填姓名相同。" if actual==name else "主语片段与手填姓名有差异。")
            result.append("相同写法不能确定身份，初评不改变知识发布或检索。")
    fresh()
    if save is not None:
        review.record_first(path,save)
        fresh()
    return dict(id=uid,title=title,index=position,total=len(visible),recorded=len(done),
                pageTarget=target,before=packet["before"],exact=text,after=packet["after"],
                fragments=[dict(number=i,text=s) for i,s in packet["focus"] if i in available],
                choices={k:list(sr.FIELDS[k]) for k in review.LABELS},people={},labels=labels,
                saved=bool(prior),limit=prior["limit"] if prior else None,scopeReport=result,
                pending=review.next_position(len(ids),done,position),model=None,alternative=None,basis=None)
