"""Join disjoint batches of chapter leads without conflating their source judgments."""
from ..academic_reading import ensure
from . import argument_roles as roles,chapter_lookups as look
from .ordered_wiki import selected_dependencies

VERSION="chapter-supplement-3"


def filters(query):
    """A prefix only. Preserve the remainder of the researcher's wording."""
    tags=set()
    while query:
        tag,_,rest=query.partition(" ")
        if tag not in {"#新增","#近读","#同分句"}:
            break
        tags.add(tag)
        query=rest.lstrip()
    level="focused" if "#近读" in tags else "same_clause" if "#同分句" in tags else "all"
    return "#新增" in tags,level,query


def neighborhood(src,book,group):
    """Require the actual matched marker, not another instance elsewhere in the sentence."""
    node,refs=group[0]
    near=roles.bound_cues(src.book,refs["basis"],refs["word"],src.title)
    other=roles.nearby(book,refs["line"],refs["other"])
    matched=[]
    for n,p in group:
        ensure((n["origin"],n["target"],n["listed"])==(src.unit["id"],refs["line"]["id"],node["listed"])
               and all(p[k]==refs[k] for k in ("basis","word","line","other")),"mixed_evidence")
        if other.get(n["cue"])==p["signal"]:
            matched.append(n["cue"])
    # This is an optional reading filter, never evidence of agreement or relevance.
    return near,matched,bool(matched and (near or node["listed"]))


def combine(base,delta,additional):
    """Each target must come from the same authorized pages and the same sentence runs."""
    ensure(base["snapshot"]==delta["snapshot"] and base["atlas"]==delta["atlas"]
           and base["counts"]["lines"]==delta["counts"]["lines"],"changed_target")
    added=set(additional)
    ensure(added and len(added)==len(additional),"ambiguous_increment")
    result={}
    seen=set()
    for current,new in ((base,False),(delta,True)):
        for edition,items in current["by_origin"].items():
            for row in items:
                uid=row["unit"]
                slot=uid,row["location"],row["kind"]
                ensure((uid in added)==new and slot not in seen,"mixed_batches")
                seen.add(slot)
                result.setdefault(edition,[]).append(row)
    return dict(base,by_origin=result,counts=dict(lines=base["counts"]["lines"],
                matches=sum(d["counts"].get("matches",0) for d in (base,delta))))


def include(level,detail):
    _,same,focused=detail
    ensure(level in ("all","same_clause","focused"),"invalid_level")
    return level=="all" or (bool(same) if level=="same_clause" else focused)


def graph(index,book,pairs,*,withdrawn=()):
    """Suppress a reading before following its links, even for full-sentence excerpts."""
    off=set(withdrawn)
    if off:
        for uid,src in index.origins.items():
            entry,=[e for e in src.record["entries"] if e["unit"]["id"]==uid]
            if src.record["source"]["model"] in off or off.intersection(selected_dependencies(src.view,entry)):
                off.add(uid)
    return look.graph(index,book,pairs,withdrawn=off)
