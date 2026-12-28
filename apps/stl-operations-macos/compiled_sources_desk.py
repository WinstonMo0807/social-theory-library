"""Question-led source checks on the current private book compilation, never on a blind panel."""
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from catalog.models import Work
from catalog.services.academic_reading import digest, ensure
from catalog.services.academic_wiki import page_link
from catalog.services.discovery_projection import active_generation
from catalog.services.research import (book_review, reading_alternatives, reading_terms, scan_dependencies,
                                       scan_queue, selection_readings)
from catalog.services.retrieval.continuous_notes import narrow
from catalog.services.retrieval import reading_routes, report_book as paging, route_documents, route_search
from blind_review import BASE, last, read
from chapter_catalog import MANIFEST, allowed, current_operator
from context_desk import artifact
from continuous_desk import pieces
from ordered_desk import compilation, latest

STATUS = "compiled-sources.status.jsonl"
VERSION = "compiled-sources-1"


def signature():
    return digest([VERSION, *[sha256(Path(p).read_bytes()).hexdigest() for p in
                  (__file__, reading_routes.__file__,route_search.__file__,route_documents.__file__,
                   book_review.__file__,reading_alternatives.__file__,scan_dependencies.__file__,
                   reading_terms.__file__,selection_readings.__file__)]])


def heads():
    branch,_ = compilation(latest())
    return branch,last(BASE/book_review.STATUS),last(BASE/scan_dependencies.STATUS)


def eligible(state):
    branch,knowledge,layout = state
    report = artifact(knowledge["checkpoint"])
    book_review.active(branch,knowledge,report)
    return reading_alternatives.usable(report,layout,artifact(layout["checkpoint"]),
                                       scan_dependencies.VERSION,scan_queue.INDEX)


def validate(index, state, generation, program):
    ensure(index["version"]==VERSION and index["code"]==program and index["publication"] is False
           and index["academic_acceptance"] is None and generation and index["generation"]==str(generation.pk)
           and index["heads"]==[h["checkpoint"] for h in state], "stale_compiled_sources")


def scoped(index, scope, visible, check, fetch=artifact):
    """Only open the selected partitions. Discarding one limit invalidates the whole draft."""
    units = {}
    def volumes(wanted):
        for ed,revision in wanted.items():
            check()
            slot = index["volumes"][ed]
            ensure(slot["revision"]==revision,"changed_edition")
            part = fetch(slot["handle"])
            ensure(part["edition"]==ed and part["revision"]==revision and
                   len(part["groups"])==slot["count"] and not units.keys() & part["groups"].keys()
                   and part["groups"].keys()<=visible,"unavailable_group")
            units.update(part["groups"])
            yield part

    guide = route_search.ReadingGuide(volumes,scope,index["generation"],check)
    actual = set()
    for pid,paths in guide.paths.items():
        for path in paths:
            ensure(path["edge"] is None and path["origin"]==path["end"]==pid
                   and path["unit"] in units,"unverified_relation")
            actual.add((path["unit"],pid))
    expected = set()
    for uid,group in units.items():
        evidence = group["evidence"]
        ensure(len(evidence)==len({pid for pid,_ in evidence}) and
               any(role=="supports" for _,role in evidence) and
               all(role in book_review.ROLES and pid in guide.positions and
                   guide.positions[pid]["proof"]["edition"]==group["edition"] for pid,role in evidence),
               "incomplete_group")
        expected.update((uid,pid) for pid,_ in evidence)
    ensure(expected==actual,"missing_evidence")
    return guide,units


def matches(guide, seeds):
    """Return a draft once even when two supporting excerpts match. Keep distinct uses."""
    found = {}
    for pid in seeds:
        for uid in sorted({p["unit"] for p in guide.paths[pid]}):
            found.setdefault(uid,set()).add(pid)
    return list(found.items())


def literal(query):
    phrase = reading_terms.quotation(query)
    if phrase is not None:
        return phrase
    ensure(not query.startswith(('"','“','「')), "incomplete_quote")
    return query if len(route_search.tokens(query))<2 else None


def contains(book,ref,phrase):
    text = "".join(book.verify(ref))
    start = text.find(phrase)
    while start>=0:
        selected = narrow(book,ref,start,start+len(phrase))
        if reading_terms.consecutive(selected,book):
            return True
        start = text.find(phrase,start+1)
    return False


def pages(guide, item, access, pids, check):
    numbers = {s["page_number"] for pid in pids for s in guide.positions[pid]["proof"]["segments"]}
    return selection_readings._read_pages(item,access,numbers,check)


def exact(guide, books, access, phrase, check):
    # Token presence cannot prove adjacency. Very short terms may have no token at all.
    grouped = defaultdict(list)
    for pid,row in guide.positions.items():
        grouped[row["proof"]["edition"]].append(pid)
    for ed in sorted(grouped):
        book = pages(guide,books[ed],access,grouped[ed],check)
        for pid in sorted(grouped[ed]):
            check()
            if contains(book,guide.positions[pid]["proof"],phrase):
                yield pid
        del book


def read_cards(user, g, guide, units, books, access, titles, rows, check):
    auth = route_documents.expected_scope(user,guide,g)
    docs = {d for uid,_ in rows for pid,_ in units[uid]["evidence"] for d in guide.positions[pid]["windows"]}
    if docs:
        verified = route_documents.reconstruct(guide,g,*auth,sorted(docs),check)
        ensure(verified.keys()==docs,"incomplete_readback")
    # Keep at most one volume open. Do not join quotations from different editions.
    by_edition = {}
    for uid,seeds in rows:
        by_edition.setdefault(units[uid]["edition"],[]).append((uid,seeds))
    found = {}
    for ed,subset in by_edition.items():
        check()
        book = pages(guide,books[ed],access,
                     (pid for uid,_ in subset for pid,_ in units[uid]["evidence"]),check)
        for uid,seeds in subset:
            group = units[uid]
            proof = []
            for pid,role in sorted(group["evidence"],key=lambda pair:pair[0] not in seeds):
                check()
                ref = guide.positions[pid]["proof"]
                label = ("匹配原文" if pid in seeds else "同稿补读")+" · "+book_review.ROLES[role]
                proof.extend(pieces(book,ref,label))
            text = "标注只说明机稿怎样使用这些原文。发言者、原意和论证关系待核。"
            if group["needs_scope"]:
                text += "机稿未写明适用范围。"
            if group["revisit"]:
                text += "需回读上下文。"
            found[uid] = dict(id=uid,title=titles[ed],kind="原文与同稿引据 · 机器待核",text=text,proofs=proof)
        del book
    ensure(route_documents.expected_scope(user,guide,g)==auth,"changed_access")
    return [found[uid] for uid,_ in rows]


def open_sources(user, request, check, limit):
    selected = request["editions"]
    query = request.get("query","").strip()
    manifest = read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    def access():
        return allowed(current_operator(user),manifest,selected)
    statuses,books = access()
    ids = sorted(selected or books)
    scope = {ed:books[ed]["revision"] for ed in ids}
    state, pointer, g = heads(), last(BASE/STATUS), active_generation()
    stamp = digest([VERSION,str(user.pk),scope,query,pointer,state])
    def current():
        check(True)
        ensure(access()==(statuses,books) and heads()==state and last(BASE/STATUS)==pointer
               and active_generation()==g,"changed_reading")
    if not pointer or pointer.get("heads")!=[h["checkpoint"] for h in state]:
        current()
        return dict(shelf=[],stamp=stamp,blocks=[],hits=[],cursor=None,
                    message="当前编纂的引据尚未同步，已暂停追读。原文检索仍可单独使用。")
    index = artifact(pointer["checkpoint"])
    validate(index,state,g,signature())
    ensure(all(index["volumes"][ed]["revision"]==item["revision"] for ed,item in books.items()),
           "changed_catalogue")
    visible = eligible(state)
    names = dict((str(k),v) for k,v in Work.objects.filter(pk__in={b["work"] for b in books.values()})
                 .values_list("pk","title"))
    titles = {ed:names[b["work"]] for ed,b in books.items()}
    shelf = []
    for ed in sorted(books,key=lambda e:(titles[e],e)):
        item = books[ed]
        n = index["volumes"][ed]["count"]
        ref = dict(asset=item["asset"],rev=item["rev"],segments=[dict(page_number=1)])
        shelf.append(dict(id=ed,title=titles[ed],pilot=bool(n),url=page_link(ref),
                          info=f"可查 {n} 份机稿的原文引据" if n else "暂无可查机稿，可用全文检索"))
    total = sum(index["volumes"][ed]["count"] for ed in ids)
    msg = f"当前 {len(ids)} 版，{total} 份机稿可供核读。只查引据原文，不匹配机器释义。"
    blocks,cursor = [],None
    if not query or not total:
        ensure(request.get("cursor") is None,"stale_cursor")
        msg += ("未编原文请另查全文。" if query else "可选一版或两版，短词或加引号的原话逐字查找。")
    else:
        current()
        guide,units = scoped(index,scope,visible,check)
        route_documents.expected_scope(user,guide,g)
        phrase = literal(query)
        if phrase is not None:
            ordered = matches(guide,exact(guide,books,statuses,phrase,check))
            msg += f"逐字核查 {len(guide.positions)} 处选段，保留原拼写、空格和标点。"
        else:
            offers = guide.suggest(query,scope,str(g.pk),limit=8)
            ordered = matches(guide,(o.excerpt for o in offers))
            msg += f"从 {len(guide.positions)} 处选段中取最多八个用词匹配的起点。"
        _,offset = paging.resume(request.get("cursor"),stamp,ids)
        ensure(not offset or (offset<len(ordered) and request["cursor"][1]==
               units[ordered[offset-1][0]]["edition"]),"stale_cursor")
        page = ordered[offset:offset+limit]
        blocks = read_cards(user,g,guide,units,books,statuses,titles,page,check)
        if len(ordered)>offset+limit:
            cursor = paging.cursor(stamp,units[page[-1][0]]["edition"],offset+limit-1)
        msg += (f"关联 {len(ordered)} 份机稿。"
                if ordered else "在已编引据中未找到匹配，未编原文请另查全文。")
    current()
    return dict(shelf=shelf,stamp=stamp,blocks=blocks,hits=[],cursor=cursor,message=msg)
