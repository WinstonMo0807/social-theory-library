"""On-demand source links in the Mac reading sheet. Masked evaluation is never an input."""
from catalog.services.academic_reading import ensure, digest
from catalog.services.research import book_review, reading_alternatives, reading_terms, scan_dependencies, scan_queue
from catalog.services.research.selection_readings import _match, _ranges
from catalog.services.retrieval.argument_reading import verify_reading
from reading.academic_reference import research_reference
from blind_review import BASE, last, read, verify_directory
from book_review_desk import reopen
from chapter_catalog import MANIFEST, allowed, current_operator
from context_desk import artifact, guard
from ordered_desk import compilation, latest


RELATIONS = dict(same_range="与所选文字相同",contains_excerpt="选区包含这处引文",
                 inside_excerpt="选区在引文内",partial="与选区部分重叠")


def inspect(view,intervals,selection,resolve,check):
    """Show other evidence in full. Never group distinct claims because they share a quotation."""
    book = view.book
    spans = _ranges(book,selection)
    ensure(any(s.strip() for s in verify_reading(book,selection,resolve,check)),"empty_selection")
    pieces,matches = {},{}
    def read_pieces(proof):
        k = proof["id"]
        if k not in pieces:
            texts = verify_reading(book,proof,resolve,check)
            pieces[k] = [dict(id=digest([k,s]),start=s["start"],end=s["end"],text=t,
                          target=dict(page=s["page_number"],asset=proof["asset"],revision=proof["rev"]))
                         for t,s in zip(texts,proof["segments"],strict=True)]
        return pieces[k]
    results = []
    for uid,entry in view.entries.items():
        check()
        evidence = entry["selected"]
        if any(not intervals.allows(p["ref"]) for p in evidence):
            continue
        for part in evidence:
            ref = part["ref"]
            if ref["id"] not in matches:
                book.verify(ref)
                matches[ref["id"]] = _match(book,spans,_ranges(book,ref))
        if not any(matches[p["ref"]["id"]] for p in evidence):
            continue
        paths = []
        for part in evidence:
            ref = part["ref"]
            hit = matches[ref["id"]]
            paths.append(dict(id=ref["id"],role=book_review.ROLES[part["role"]],
                         relation=RELATIONS[hit["relation"]] if hit else "同稿其他引据",
                         pieces=read_pieces(ref)))
        unit = entry["unit"]
        results.append(dict(id=uid,question=unit["question"],statement=unit["statement"],
                            scope=unit["scope"].strip() or "尚未写明",evidence=paths))
    return dict(selection=selection["id"],drafts=results,publication=False,academicAcceptance=None)


def open_selection(user,request):
    ensure(set(request)=={"op","selectionUses"} and request["op"]=="researchDesk","invalid_request")
    seed = request["selectionUses"]
    ensure(type(seed) is dict and set(seed)=={"edition","revision","page","start","end","checksum","stamp"}
           and type(seed["edition"]) is str and seed["edition"],"invalid_seed")
    check = guard()
    check(True)
    verify_directory(BASE)
    verify_directory(BASE/"discourse-1")
    ed = seed["edition"]
    manifest = read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    def access():
        statuses,books = allowed(current_operator(user),manifest,[ed])
        return statuses,books[ed]
    def heads():
        return tuple(last(BASE/m.STATUS) for m in (book_review,scan_dependencies))
    statuses,item = access()
    ensure(item["rev"]==seed["revision"] and item["revision"]==seed["stamp"],"changed_revision")
    snapshot = latest()
    active = compilation(snapshot) if snapshot else None
    ensure(active,"missing_review")
    source,receipt = active
    head,layout = heads()
    ensure(head and layout,"missing_knowledge")
    report,policy = artifact(head["checkpoint"]),artifact(layout["checkpoint"])
    book_review.active(source,head,report)
    visible = reading_alternatives.usable(report,layout,policy,scan_dependencies.VERSION,scan_queue.INDEX)
    records = []
    view = reopen(item,statuses,artifact(receipt["books"][ed]),snapshot[1]["index"][ed],
                  visible,check,records,nominate=True)
    book = view.book
    n = seed["page"]
    ensure(type(n) is int and 1<=n<=len(book.pages) and seed["checksum"]==book.pages[n-1].checksum,"changed_page")
    ref = book.evidence([(n,seed["start"],seed["end"])])
    disputed = reading_terms.disputed_for(policy,ed,records)
    intervals = reading_terms.Intervals(book,records,disputed,check)
    result = inspect(view,intervals,ref,lambda p:research_reference(user,book,p),check)
    check(True)
    ensure(access()==(statuses,item) and compilation(latest())[0]==source and heads()==(head,layout),
           "changed_while_reading")
    return result
