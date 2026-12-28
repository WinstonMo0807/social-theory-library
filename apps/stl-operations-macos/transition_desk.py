"""Only adjacent, current sources may reach the librarian. No experiment controls in the desk."""
from hashlib import sha256
from pathlib import Path

from catalog.models import Work
from catalog.services.academic_reading import authorized_volume, digest, ensure
from catalog.services.academic_wiki import page_link
from catalog.services.retrieval import argument_evidence as ev, transition_locations as nav, report_book as paging
from blind_review import BASE, read, verify_directory
from chapter_catalog import MANIFEST, allowed, current_operator
from context_desk import access, artifact, guard
from continuous_desk import pieces
from ordered_desk import SHELF

PLAN = "3a078b7472b0ce50bcb87809af4c5997ef716cf1509140565c7fee45ce47ca75"
RESULTS = "b0924e8c5ad094fff9e817a2f63febc1da33bffc36ebee1d145e5fc07b39b67b"
LOCATIONS = "01e7425da6628ffab7686cb95ec26a203280b38f45963e8a27c227fe4f9c7f2a"
LIMIT = 20
NAMES = dict(example="举例",reason="原因",result="结论",contrast="转折")


def fingerprint(module):
    return sha256(Path(module.__file__).read_bytes()).hexdigest()


def inputs():
    verify_directory(BASE / "transition-1")
    plan = read("transition-1/plan.json",PLAN)
    replies = read("transition-1/responses.json",RESULTS)
    index = read("transition-1/locations.json",LOCATIONS)
    protocol = plan["protocol"]
    ensure(index["version"]==fingerprint(nav) and replies["plan"]==index["plan"]==PLAN and
           protocol[-1]==SHELF and replies["state"]=="unreviewed" and
           protocol[:4]==[fingerprint(m) for m in (ev,nav.at,nav.at.rq,ev.clauses)], "changed_protocol")
    chosen = {choice["id"]:ed for ed,choice in plan["selection"]}
    selected = {}
    for case, row in zip(plan["cases"],replies["results"],strict=True):
        if case["arm"]!="intact":
            continue
        ed = chosen[case["pair"]]
        ensure(ed not in selected and row["input"]==case["input"] and not case["context"],"duplicate")
        selected[ed] = (case,row,protocol[5])
    ensure(len(selected)==len(chosen)==12,"missing_samples")
    return index["books"],selected


def render(book,title,record,left,right,sample):
    uid,_,_,kind,_,_,flags = record
    lines = ["原文有连接词，需核对说话人、所指和适用条件。"]
    if set(flags) & nav.at.GUARDS:
        lines.append("留意引号或句尾边界，必要时回原页补读。")
    proofs = []
    for name,ref in zip("甲乙",(left,right)):
        proofs.extend(pieces(book,ref,name+" · 原句"))
    if sample and uid==sample[0]["pair"]:
        case,row,model = sample
        ensure(case["arm"]=="intact" and case["kind"]==kind and
               case["source"]==[left["id"],right["id"]],"different_target")
        a,b = [ev.side(book,nav.at.rq.cr.Line(ref,(),(),(),0)) for ref in (left,right)]
        raw = artifact(row["input"],row["answer"])
        result = ev.bind(book,a,b,model,raw)
        ensure(result["input"]==row["input"] and digest(result)==row["bound"],"changed_sample")
        if result["status"]=="candidate":
            notebook = ev.notebook(book,[(a,b,model,raw)])
            ensure(len(notebook.graph.collection(kind="relation"))==1,"missing_relation")
            lines.append("机器提出，待核 · "+result["relation"])
        else:
            reasons = dict(missing_clause="未选齐原文分句",unbound_speaker="称谓无法在原句唯一定位",
                           undecided="方向或作用未明",open_issue=result["gap"],empty_reason="缺少说明")
            gap = "、".join(reasons[k] for k in result["review"])
            lines.append("暂不连线 · "+gap)
        if result["reason"].strip():
            lines.append("机器说明，尚未核定 · "+result["reason"])
        for name,ref in result["clauses"].items():
            proofs.extend(pieces(book,ref,name+" · 机器所选分句"))
        for name,ref in result["suggested_voices"].items():
            proofs.extend(pieces(book,ref,name+" · 称谓原词，归属待核"))
    return dict(id=uid,title=title,kind=NAMES[kind]+"提示 · 未核定",text="\n".join(lines),proofs=proofs)


def open_transitions(user, request):
    access(user)
    check = guard()
    check(True)
    selected = request.get("editions")
    query,category = request.get("query",""),request.get("category")
    ensure(request.get("discourse") is True and request.get("section")=="transitions" and
           type(query) is str and len(query)<=500 and "\x00" not in query and category in ("all","review",*NAMES)
           and type(selected) is list and len(selected)<=2 and all(type(e) is str for e in selected)
           and len(set(selected))==len(selected) and
           not set(request)-{"op","discourse","section","editions","query","category","cursor"},"request")
    query = query.strip()
    manifest = read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    statuses,books = allowed(current_operator(user),manifest,selected)
    index,samples = inputs()
    ensure(index.keys()==manifest.keys(),"wrong_shelf")
    titles = {str(k):t for k,t in Work.objects.filter(pk__in=[v["work"] for v in books.values()])
              .values_list("pk","title")}
    def item(e):
        b = books[e]
        ref = dict(asset=b["asset"],rev=b["rev"],segments=[dict(page_number=1)])
        count = index[e]
        n = (count["count"] if category=="all" else int(e in samples) if category=="review"
             else count["grouped"].get(category,0))
        return dict(id=e,title=titles[b["work"]],url=page_link(ref),info=f"本类 {n} 处 · 筛词前")
    shelf = sorted((item(e) for e in books),key=lambda b:(b["title"],b["id"]))
    eds = sorted(selected)
    stamp = digest([PLAN,RESULTS,LOCATIONS,str(user.pk),[books[e] for e in eds],category,query])
    first,skip = paging.resume(request.get("cursor"),stamp,eds)
    blocks,last,more = [],None,False
    for ed in eds[first:]:
        check()
        book = authorized_volume(books[ed],statuses,check)
        table = artifact(index[ed]["digest"])
        atlas = artifact(manifest[ed]["atlas"])
        sample = samples.get(ed)
        ids = [sample[0]["pair"]] if sample else []
        span = 0
        for i,(record,a,b) in enumerate(nav.matches(book,atlas,table,query,category,check,ids)):
            span += 1
            if i<skip:
                continue
            if len(blocks)>=LIMIT:
                more = True
                break
            blocks.append(render(book,titles[books[ed]["work"]],record,a,b,sample))
            last = paging.cursor(stamp,ed,i)
        ensure(skip<=span,"lost_position")
        if more:
            break
        skip = 0
    ensure(allowed(current_operator(user),manifest,selected)==(statuses,books),"changed_scope")
    check(True)
    message = ("选一版或两版，逐处查看两句原文。机器抽查仅覆盖部分版本。" if not eds else
               f"本批 {len(blocks)} 处。按原文逐句筛词。连接词只提示核读位置。" +
               ("还有下一批。" if more else "本次范围已查完。"))
    return dict(shelf=shelf,stamp=stamp,blocks=blocks,hits=[],message=message,cursor=last if more else None)
