"""A bounded reading list from unmodified revision pages. No new index or model."""
from collections import Counter

from catalog.models import Work,RevisionPage
from catalog.services.academic_reading import digest, ensure
from catalog.services.retrieval import argument_return as ar
from catalog.services.retrieval import comparison_reading as cr
import context_desk as ctx

LABELS = {"question":"先读与问题同词的原句", "limits":"补看可能的限定、否定或异议", "other":"另看一处用法"}
SIDES = {"first":"第一问","second":"第二问","limits":"可能的限定或异议"}


def compare(user,query,focus,statuses,allowed,titles,check):
    ensure(type(focus) is list and len(focus)==2 and
           all(type(v) is str and len(v)<=160 and "\0" not in v for v in focus),"bad_questions")
    prompts = [s.strip() for s in focus]
    if (not 2<=len(query.strip())<=64 or prompts[0]==prompts[1] or
            not all(any(c.isalpha() for c in v) for v in [query,*prompts])):
        return [],"先输入共用原词（2 至 64 字），再分别填写两个不同的问题。每问不超过 160 字。"
    question = cr.Comparison(query.strip(),*prompts)
    result = cr.supplement(question,user,sorted(allowed),[],check)
    contexts = result["contexts"]
    ids = [r["line"]["segments"][0]["page_id"] for r in contexts]
    checksums = {str(pk):checksum for pk,checksum in RevisionPage.objects.filter(pk__in=ids,
                 document_revision_id__in=[v["rev"] for v in allowed.values()]).values_list("pk","content_hash")}
    ensure(set(ids)==checksums.keys(),"unavailable_page")
    rows = []
    for i,r in enumerate(contexts):
        line = r["line"]
        s, = line["segments"]
        marks = []
        for signal in r["signs"]:
            t, = signal["ref"]["segments"]
            marks.append([ar.cues.ROLES.index(signal["kind"]),t["start"],t["end"]])
        row = [s["start"],s["end"],marks,[]]
        rows.append((i,(line["edition"],s["page_number"],ids[i],checksums[ids[i]],row,None)))
    hits = ctx.render(rows,statuses,allowed,titles,ctx.MentionIndex({"entries":[]}),None,
                      question.word,"any",check,user)
    notes = result["notes"]
    for hit,r in zip(hits,contexts,strict=True):
        line = r["line"]
        seg, = line["segments"]
        node, = [item for item in notes.graph.backlinks(line["id"]) if item["kind"]=="同词线索"]
        ensure(node["id"] in notes.notes and not node["publication_eligible"] and
               hit["edition"]==line["edition"] and digest(hit["info"])==seg["content_hash"],"changed")
        hit["pairLabel"] = SIDES[r["side"]]+" · 待核"
    msg = (f"在 {len(allowed)} 版的 {result['pages']} 个含原词的页面找到 {result['matches']} 个句段。"
           f"分开选读 {len(hits)} 处。共用词形不保证同义，须回读前后文判断。")
    if result["unfilled"]:
        msg+=" 暂未选出独立页的线索有"+"、".join(SIDES[k] for k in result["unfilled"])+"。"
    return hits,msg


def search(user, request):
    ctx.access(user)
    ctx.verify_directory(ctx.BASE)
    check = ctx.guard()
    check(True)
    manifest = ctx.artifact(ctx.MANIFEST)
    selected = request.get("editions",[])
    query = request.get("query","")
    dual = request.get("role")=="comparison"
    keys = {"op","context","role","editions","query"}
    if dual:
        keys.add("focus")
    ensure(type(selected) is list and len(selected)<=2 and
           all(type(k) is str and k in manifest["books"] for k in selected) and
           len(set(selected))==len(selected) and type(query) is str and len(query)<=500 and
           "\0" not in query and not set(request)-keys and
           (request.get("role")=="return" or dual) and request.get("context") is True,"unsupported_request")
    principal,statuses,allowed = ctx.authorized(user,manifest,selected)
    _,_,visible = ctx.authorized(user,manifest,[])
    labels = {str(k):t for k,t in Work.objects.filter(pk__in={v["work"] for v in visible.values()})
              .values_list("pk","title")}
    titles = {ed:labels[b["work"]] for ed,b in visible.items()}
    words = ar.quoted_terms(query) or [query.strip()]
    hits,counts = [],Counter()
    message = "输入原词，或在问题中用中文引号标出原词。一次可查一至四种写法，每种 2 至 64 字。"
    if dual:
        hits,message = compare(user,query,request.get("focus"),statuses,allowed,titles,check)
        counts.update(v["edition"] for v in hits)
    elif len(words)<=4 and all(2<=len(x)<=64 and any(c.isalpha() for c in x) for x in words):
        data = ar.collect(user,query,check,editions=sorted(allowed),explicit=words)
        choices = ar.select(data,[])
        bound = ar.expand(user,data,[],check)
        counts.update(r["edition"] for r in data["rows"])
        rows = []
        for i,record in enumerate(choices):
            r = record["hit"]
            words_here = [r["start"],r["end"],r["marks"],[]]
            rows.append((i,(r["edition"],r["page"],r["pk"],r["checksum"],words_here,None)))
        # No lexicon postings are used. The shared renderer validates the exact phrase or page.
        hits = ctx.render(rows,statuses,allowed,titles,ctx.MentionIndex({"entries":[]}),None,
                          query,"any",check,user)
        for hit,ref in zip(hits,bound,strict=True):
            seg, = ref["line"]["segments"]
            ensure(hit["edition"]==ref["line"]["edition"] and digest(hit["info"])==seg["content_hash"],
                   "reading_changed")
            hit["pairLabel"] = LABELS[ref["purpose"]]
        message = (f"所选 {len(allowed)} 版中，{len(counts)} 版共 {sum(counts.values())} 个命中句段。"
                   f"选列 {len(hits)} 处原文。提示词不证明学术关系。可用不限类型按原词继续排查。")
    label = "选列" if dual else "本次"
    shelf = [dict(id=ed,title=titles[ed],url="",info=(f"{label} {counts[ed]} 处" if ed in allowed else "范围外"))
             for ed in visible]
    ctx.access(user)
    ensure(ctx.authorized(user,manifest,selected)==(principal,statuses,allowed) and
           ctx.authorized(user,manifest,[])[2]==visible,"changed_access")
    check(True)
    stamp = [cr.VERSION,principal,allowed,query,request["focus"]] if dual else [ar.VERSION,principal,allowed,query]
    return dict(shelf=shelf,hits=hits,blocks=[],message=message,stamp=digest(stamp))
