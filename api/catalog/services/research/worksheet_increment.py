"""A bounded comparison of two actual readings of the same public, machine-only worksheet."""
from collections import defaultdict
from itertools import combinations

from ..academic_reading import digest, ensure

VERSION = "public-worksheet-change-1"
DRILL = ("来源暂缓演练。甲处待核，相关稿件暂不显示。",
         "来源暂缓演练。甲乙两处均待核，共同涉及的稿件只暂缓一次。",
         "来源暂缓演练。甲处已复核，乙处涉及的稿件仍暂缓。")


def select_pair(uses, arrivals, check):
    """Consider only sentences sharing a draft. Require independent and joint dependencies."""
    affected, parents = {}, defaultdict(list)
    for mid,(direct,context) in uses.items():
        check()
        ensure(not direct & context, "ambiguous_witness")
        if direct:
            affected[mid] = direct | context
            for uid in affected[mid]:
                parents[uid].append(mid)
    best = None
    # Overlap must actually involve new material, not an unrelated historical example.
    for uid in sorted(arrivals):
        check()
        for a,b in combinations(sorted(parents[uid]),2):
            left,right = affected[a],affected[b]
            if not left-right or not right-left:
                continue
            rank = (-len(arrivals & uses[a][0] & uses[b][0]),-len(left & right),-len(left | right),a,b)
            if best is None or rank < best:
                best = rank
    ensure(best is not None, "no_new_overlap")
    return best[-2:]


def stamp(result, label):
    """Render an unmistakable exercise warning without changing the source blocks."""
    page=result.page
    draft=page["draft"]
    ensure(label in DRILL and not any(s in draft["content"] for s in DRILL),"unexpected_notice")
    text="> "+label+"\n\n"+draft["content"]
    return dict(page,draft=dict(draft,content=text,revision=digest([text,draft["dependencies"]])))


def compare(old, new, check, current, verify_positions):
    """Two fixed selections only. No draft or source is automatically sent to a service."""
    current()
    book,_,sheet,signals,visible,_ = new.inputs
    before,_,former,_,_,_ = old.inputs
    first,latest = old.original,new.original
    previous,active = set(first.scope),set(latest.scope)
    added = active-previous
    ensure(book.source.get("access")==before.source.get("access")=="public"
           and book.snapshot==before.snapshot and sheet.spec==former.spec
           and sheet.spec["status"]=="draft" and previous and previous<active
           and active<=set(visible) and all(not signals[k]["hold"] for k in active),
           "unavailable_update")
    for uid in previous:
        check()
        ensure(sheet.blocks[uid]==former.blocks[uid]
               and first.graph.nodes[uid]==latest.graph.nodes[uid]
               and first.scope[uid]==latest.scope[uid],"changed_previous_block")
    a,b=select_pair(new.uses,added,check)
    left,right=(set.union(*new.uses[x]) for x in (a,b))
    common=left & right
    ensure(active-(left|right) and added & common,"no_independent_material")
    pages=[]
    stats=[]
    cases=({}, {}, {"A":a}, {"A":a,"B":b}, {"B":b}, {})
    expected=(previous,active,active-left,active-(left|right),active-right,active)
    for i,(events,ids) in enumerate(zip(cases,expected,strict=True)):
        check()
        view = old if i==0 else new
        result,row = view.project(events)
        ensure(ids==result.scope.keys() and ids==dict(result.page["draft"]["dependencies"]).keys()
               and all(not n["publication_eligible"] and not n["retrieval_eligible"]
                       for n in result.graph.nodes.values()),"stale_dependency")
        refs=verify_positions(view,result)
        ensure(refs>0,"no_positions")
        page=stamp(result,DRILL[i-2]) if events else result.page
        pages.append(page)
        stats.append(dict(row,links=refs,bytes=len(page["draft"]["content"].encode())))
    ensure(pages[1]==pages[-1] and len({digest(p) for p in pages})==5
           and not any(s in pages[-1]["draft"]["content"] for s in DRILL),"failed_restoration")
    current()
    return pages,dict(before=len(previous),added=len(added),current=len(active),
                      shared=len(common),shared_added=len(common & added),
                      sources=[a,b],stages=stats)
