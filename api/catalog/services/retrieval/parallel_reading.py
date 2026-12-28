"""Optional second request for a staff member. The primary list never enters a new ranking."""
from ..academic_reading import ensure
from . import route_documents


def included(proof, source):
    """An excerpt needs complete coverage, including every page. Titles and text similarity do not count."""
    return (proof["edition"],proof["rev"],proof["asset"]) == (
        source["edition"],source["revision"],source["asset"]) and bool(proof["segments"]) and all(
        any(t["page_number"]==s["page_number"] and t["start"]<=s["start"]<s["end"]<=t["end"]
            for t in source["segments"]) for s in proof["segments"])


def additional(guide, offers, original):
    """original contains already revalidated addresses only. A partial window still needs a full citation."""
    ensure(len(offers)<=8, "unexpected_budget")
    visible=[]
    for offer in offers:
        proof=guide.positions[offer.excerpt]["proof"]
        if any(included(proof, source) for source in original):
            continue
        visible.append(offer)
    return tuple(visible)


def supplement(user, readings, generation, query, check, *, original=(), limit=8):
    """Private separate result. Never receives a mutable candidate pool, a vector or an LLM."""
    check()
    before=readings.sync()
    guide=readings.available(check)
    ensure(type(limit) is int and 0<=limit<=8 and len(original)<=120 and all(
        loc["edition"] in guide.scope and loc["segments"] for loc in original), "wrong_scope")
    offers,_=route_documents.resolve(user,guide,generation,query,check,limit=limit)
    check()
    ensure(all(readings.allows(v) for v in offers) and readings.sync()==before,
           "changed_readings")
    return additional(guide,offers,original)
