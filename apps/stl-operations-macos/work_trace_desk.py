"""Reopen a work-name lead and search the authorized target editions. No model or claim."""
from collections import Counter
import re
import unicodedata

from catalog.models import RevisionPage
from catalog.services.research import edition_labels as metadata
from catalog.services.academic_reading import authorized_volume, digest, ensure
from catalog.services.research import work_mentions as wm
from reading.academic_reference import research_reference
import context_desk as desk

LIMIT=12


def seal(user_id,allowed,uid):
    return digest(["work-trace-1",desk.WORK_MENTIONS,user_id,allowed,uid])


def labels(value):
    """Only the numbers printed in the clue. Do not manufacture intermediate range pages."""
    numbers=re.findall("[0-9]+",unicodedata.normalize("NFKC",value))
    ensure(len(numbers) in (1,2),"invalid_numbers")
    return list(dict.fromkeys(numbers))


def trace(book,quote,numbers,check,mapping=None):
    """Keep every overlap. A matched number does not determine the quoted publication."""
    if quote:
        for ref in book.literal(quote,check,spacing="ignore_space"):
            parts=book.verify(ref)
            actual="".join(parts)
            ensure("".join(actual.split())=="".join(quote.split()),"different_phrase")
            yield ("exact" if actual==quote else "spacing"),ref
    if numbers:
        for page in book.pages:
            if page.number%32==1:
                check()
            if (page.label or "").strip() in numbers:
                yield "label",page
        # Show potential working labels after all fixed labels, without replacing them.
        if mapping:
            for page in book.pages:
                if page.number%128==1:
                    check()
                candidate=metadata.annotations(page,mapping)["suggested"]
                if candidate and candidate in numbers:
                    yield "suggestion",page


def target(book,page):
    return dict(asset=book.source["asset"],revision=book.source["rev"],page=page.number)


def original(user,book,ref,kind,mapping=None):
    # Use the ordinary reader's reference checks, including per-page checks for long spans.
    if len(ref["segments"])<=20:
        research_reference(user,book,ref)
    else:
        for s in ref["segments"]:
            research_reference(user,book,book.evidence([(s["page_number"],s["start"],s["end"])]))
    pieces=[]
    for s,text in zip(ref["segments"],book.verify(ref),strict=True):
        p=book.pages[s["page_number"]-1]
        a,b=s["start"],s["end"]
        pieces.append(dict(metadata.annotations(p,mapping),id=s["page_id"],target=target(book,p),printed=p.label or "",
                           exact=text,start=a,end=b,before=p.text[max(a-70,0):a],after=p.text[b:b+70]))
    return dict(id=ref["id"],kind=kind,pieces=pieces)


def inspect(user,request):
    desk.access(user)
    ensure(set(request)-{"stamp"}=={"op","workTrace","offset"} and request["op"]=="researchDesk","invalid_request")
    seed=request["workTrace"]
    start=request["offset"]
    ensure(type(seed) is dict and set(seed)=={"id","seal","editions"} and
           type(start) is int and start>=0 and start%LIMIT==0,"bad_cursor")
    selected=seed["editions"]
    ensure(type(selected) is list and len(selected)<=2 and all(type(k) is str for k in selected)
           and len(set(selected))==len(selected) and type(seed["id"]) is str,"bad_editions")
    check=desk.guard()
    check(True)
    desk.verify_directory(desk.BASE)
    from book_review_desk import term_guide
    manifest,guide,index=term_guide()
    who,statuses,allowed=desk.authorized(user,guide,selected)
    ensure(manifest==desk.MANIFEST and seed["seal"]==seal(who,allowed,seed["id"]),"scope_changed")
    leads=wm.select(desk.artifact(desk.WORK_MENTIONS),manifest,index,allowed,"work_mentions","",False,check)
    row=next((r for r in leads if r[-1]["id"]==seed["id"]),None)
    ensure(row is not None,"missing_mention")
    ed,n,pid,checksum,bounds,frame=row
    source=allowed[ed]
    page=RevisionPage.objects.get(pk=pid,document_revision_id=source["rev"],page_number=n,content_hash=checksum)
    left,right,_=wm.bind(page,source,frame,index,bounds[:2])
    clues=frame["marks"]
    ensure("quotes" in clues or "pages" in clues,"no_clue")
    quote=printed=""
    if "quotes" in clues:
        a,b=clues["quotes"]
        quote=page.text[a+1:b-1]
    if "pages" in clues:
        a,b=clues["pages"]
        printed=page.text[a:b]
    numbers=labels(printed) if printed else []
    editions=[item for item in allowed.values() if item["work"]==frame["target"]]
    ensure(editions and source["work"]!=frame["target"],"wrong_target")
    targets={item["edition"]:item for item in editions}
    cards=metadata.publications(targets,statuses)
    title=" / ".join(dict.fromkeys(c["title"] for c in cards.values()))
    def current_labels():
        return {ed:metadata.page_map(user,item,check) for ed,item in targets.items()}
    maps=current_labels()
    stamp=digest(["work-trace-labels-1",seed,cards,maps])
    ensure((start==0 and "stamp" not in request) or request.get("stamp")==stamp,"stale_page_labels")
    stats,results,position=[],[],0
    for ordinal,item in enumerate(editions,1):
        check()
        book=authorized_volume(item,statuses,check,raw_only=True)
        counts=Counter()
        mapping=maps[item["edition"]]
        card=cards[item["edition"]]
        for kind,match in trace(book,quote,numbers,check,mapping):
            counts[kind]+=1
            if start<=position<start+LIMIT:
                if kind in ("label","suggestion"):
                    result=dict(id=digest([kind,item["rev"],match.key]),kind=kind,
                                pieces=[dict(metadata.annotations(match,mapping),id=match.key,
                                             target=target(book,match),printed=match.label or "",
                                             exact="",start=0,end=0,before="",after="")])
                else:
                    result=original(user,book,match,kind,mapping)
                results.append(dict(result,edition=ordinal))
            position+=1
        stats.append(dict(id=item["edition"],edition=ordinal,pages=len(book.pages),exact=counts["exact"],
                          imprint=card["imprint"],credits=card["credits"],caption=card["caption"],
                          spacing=counts["spacing"],labels=counts["label"],suggestions=counts["suggestion"],
                          checkedMapping=mapping is not None))
        del book
    ensure(start==0 or start<position,"past_end")
    check(True)
    desk.access(user)
    ensure(current_labels()==maps and metadata.publications(targets,statuses)==cards,"changed_labels")
    ensure(desk.authorized(user,guide,selected)==(who,statuses,allowed)
           and term_guide()[2].fingerprint==index.fingerprint,"lost_access")
    return dict(id=seed["id"],title=title,context=page.text[left:right],quote=quote,printed=printed,
                stats=stats,results=results,offset=start,total=position,more=start+len(results)<position,
                stamp=stamp,publication=False,citationVerified=None)
