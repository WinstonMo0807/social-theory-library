"""Collect literal chapter references, independent of any proposed argument or interpretation."""
from collections import Counter
from ..academic_notebook import Notebook
from ..academic_reading import digest, ensure
from . import chapter_map as cm

VERSION = "chapter-routes-1"


def notebook(book, outline, check, *, withdrawn=()):
    """The caller binds a sealed atlas to a current volume. Every direction is provisional."""
    ensure(outline["version"]==cm.VERSION and outline["snapshot"]==book.snapshot and
           outline["edition"]==book.source["edition"],"wrong_atlas")
    rows = []
    # Reconstruct the whole set. Otherwise omitting another chapter with the same
    # ordinal could turn an ambiguous location into a unique one.
    pointers = list(cm.pointers(book,outline,check))
    ensure(outline["pointers"]==pointers,"changed_pointer")
    for p in pointers:
        if not p["target"]:
            continue
        check()
        marker,title = p["source"],p["target"]
        exact, = book.verify(marker)
        heading, = book.verify(title)
        hit = cm.CHAPTER.match(cm.tight(heading))
        ensure(hit and cm.tight(exact)==p["marker"]==hit.group(),"wrong_marker")
        s, = marker["segments"]
        n = s["page_number"]
        text = book.pages[n-1].text
        context = book.evidence([(n,max(0,s["start"]-90),min(len(text),s["end"]+90))])
        proof = [dict(role=role,ref=r) for role,r in (
            ("ordinal",marker),("context",context),("heading",title))]
        uid = digest([VERSION,p["id"],context["id"]])
        rows.append(dict(id=uid,kind="章号线索",state="machine_candidate",edition=book.source["edition"],
                         source=marker["id"],target=title["id"],context=context["id"],evidence=proof,
                         review_flags=["referent_unconfirmed"],voice="未明",publication_eligible=False,
                         scope="同版章题",statement="章号相同，所指待核"))
    notes = Notebook(rows,{book.source["edition"]:book},withdrawn=withdrawn)
    ensure(not notes.graph.collection(kind="reading_lead"),"unexpected_ranking")
    return notes


def page_hits(book,run,word,check):
    """Only the verified direct interval, excluding the title. Never silently include another chapter."""
    title = run["title"]
    book.verify(title)
    heading, = title["segments"]
    first,start = run["start"]
    last,end = run["end"]
    ensure(not run["flags"] and run["kind"]=="chapter" and
           (first,start)==(heading["page_number"],heading["start"]) and
           (first,heading["end"])<=(last,end) and last<=len(book.pages),"wrong_interval")
    ensure(type(word) is str and 0<len(word)<=500 and "\x00" not in word,"word")
    for n in range(first,last+1):
        if (n-first)%16==0:
            check()
        text = book.pages[n-1].text
        low = heading["end"] if n==first else 0
        high = end if n==last else len(text)
        ensure(0<=low<=high<=len(text),"bad_end")
        at = text.find(word,low,high)
        if at<0:
            continue
        ref = book.evidence([(n,max(low,at-65),min(high,at+len(word)+65))])
        literal = book.evidence([(n,at,at+len(word))])
        ensure(book.verify(literal)==[word] and word in book.verify(ref)[0],"literal_mismatch")
        yield dict(literal=literal,context=ref)


def groups(book,outline,check,word="",*,withdrawn=()):
    """Return inbound notes by heading. A body hit is neither the destination nor a supporting claim."""
    ensure(type(word) is str and len(word)<=500 and "\x00" not in word,"word")
    removed = set(withdrawn)
    notes = notebook(book,outline,check,withdrawn=removed)
    result = []
    counts = Counter(p["reason"] for p in outline["pointers"] if p["target"] is None)
    for run in outline["runs"]:
        check()
        if run["kind"]!="chapter" or not run["title"] or run["flags"]:
            continue
        title = run["title"]
        links = [n for n in notes.graph.backlinks(title["id"])
                 if n["kind"]=="章号线索" and n["target"]==title["id"] and n["id"] in notes.notes]
        if not links:
            continue
        if word:
            hits = [r for r in page_hits(book,run,word,check)
                    if {v["id"] for v in r.values()}.isdisjoint(removed)]
            if not hits:
                continue
        else:
            hits = []
        result.append(dict(title=title,gaps=run["gaps"],start=run["start"],end=run["end"],
                           notes=[dict(id=notes.notes[row["id"]],marker=notes.proofs[row["source"]],
                                       context=notes.proofs[row["context"]]) for row in links],
                           hits=hits))
    return result,counts
