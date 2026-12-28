"""Read laterally from a named form, without accepting a generated academic claim.

No new index, vectors or model calls. Scan only RevisionPages in the live scope.
The primary ranking never changes. These cues prioritize a separate reading list.
"""
from collections import Counter, defaultdict
from math import log

from django.db.models import Q

from ..academic_reading import authorized_volume, digest, ensure
from ..intelligence_sentence_reading import sentence_rows
from . import scholarly_context as cues
from .academic_exact import live_scope
from .section_recall import terms
from .term_navigation import quoted_terms

VERSION = "argument-return-1"
ROLES = {
    "question": {"definition","reported","method"},
    "limits": {"condition","revision","objection","negation"},
    "other": {"note","reported","revision","objection","definition"},
}


def forms(question, explicit=()):
    ensure(isinstance(question,str) and len(question)<=500 and
           isinstance(explicit,(list,tuple)), "question")
    words = list(explicit) or quoted_terms(question)
    ensure(1<=len(words)<=4 and all(type(t) is str and 2<=len(t)<=64 and t.strip()==t
           and "\x00" not in t and any(c.isalpha() for c in t) for t in words), "specify_form")
    return list(dict.fromkeys(words))


def scan(page, item, words, question_keys):
    """Return coordinates and signals only. A line can have several roles."""
    n, pk, text, checksum = page
    ensure(digest(text)==checksum,"changed_page")
    for s in sentence_rows([(n,text)],max_chars=340):
        matches = [(word,s.start+s.text.index(word)) for word in words if word in s.text]
        if not matches:
            continue
        marks = cues.signals(s.text, s.start)
        key = digest([item["rev"],pk,s.start,s.end,digest(s.text)])
        yield dict(key=key,edition=item["edition"],page=n,pk=pk,checksum=checksum,start=s.start,end=s.end,
                   line=digest(s.text),matches=[[name,a] for name,a in matches],marks=marks,
                   shared=sorted(question_keys.intersection(terms(s.text))))


def collect(user, question, check, *, editions=None, explicit=()):
    """This object is internal and request-scoped. Reauthorize before each delivery."""
    from catalog.models import RevisionPage
    check()
    before = live_scope(user,editions)
    _,_,items = before
    allowed = {s["rev"]:s for s in items}
    ensure(len(allowed)==len(items),"duplicate_revision")
    words = forms(question,explicit)
    keys = set(terms(question))-set(terms(" ".join(words)))
    rows, pages = [], 0
    condition = Q(text__contains=words[0])
    for word in words[1:]:
        condition |= Q(text__contains=word)
    query = RevisionPage.objects.filter(condition,document_revision_id__in=list(allowed))
    fields = ("document_revision_id","page_number","pk","text","content_hash")
    for rev,n,pk,text,checksum in query.order_by("document_revision_id","page_number").values_list(
            *fields).iterator(chunk_size=32):
        if not pages%16:
            check()
        pages+=1
        rows.extend(scan((n,str(pk),text,checksum),allowed[str(rev)],words,keys))
    check()
    ensure(before==live_scope(user,editions),"scope_changed")
    return dict(scope=before,editions=editions,words=words,rows=rows,pages=pages,
                fingerprint=digest([VERSION,items,words,question]))


def overlap(row, anchors):
    return any(row["edition"]==a["edition"] and any(
               row["page"]==s["page_number"] and s["start"]<row["end"] and s["end"]>row["start"]
               for s in a["segments"]) for a in anchors)


def select(data, anchors):
    """One query-relevant sentence, one qualification cue and one contrasting context.

    Prefer different pages and exact forms in an already returned edition. A
    library-wide rescue slot remains available even after a retrieval miss.
    """
    allowed = {v["edition"]:v for v in data["scope"][2]}
    ensure(len(anchors)<=3 and all(a["edition"] in allowed and
           (a["revision"],a["asset"])==(allowed[a["edition"]]["rev"],allowed[a["edition"]]["asset"])
           and a["segments"] for a in anchors),"foreign_anchor")
    seeds = {a["edition"] for a in anchors}
    df = Counter(k for r in data["rows"] for k in r["shared"])
    total = len(data["rows"])
    candidates = []
    for r in data["rows"]:
        ensure(r["edition"] in allowed, "foreign_match")
        if overlap(r,anchors):
            continue
        signals = {cues.ROLES[i] for i,_,_ in r["marks"]}
        similarity = sum(log((total+1)/(df[k]+.5)) for k in r["shared"])
        candidates.append((r,signals,similarity))
    chosen,used,books = [],set(),set()
    for purpose,roles in ROLES.items():
        def priority(value):
            row,marks,score = value
            bias = (row["edition"] in seeds|books if purpose=="limits" else
                    row["edition"] not in books if purpose=="other" else False)
            return (bool(roles & marks) if purpose=="limits" else True, bias, score,
                    len(roles & marks), len(row["matches"]), -row["page"], row["key"])
        eligible = [v for v in candidates if (v[0]["edition"],v[0]["page"]) not in used]
        if purpose=="limits":
            eligible = [v for v in eligible if roles & v[1]]
        if not eligible:
            continue
        r,signals,_ = max(eligible,key=priority)
        chosen.append(dict(purpose=purpose,hit=r,signals=sorted(signals)))
        used.add((r["edition"],r["page"]))
        books.add(r["edition"])
    return chosen


def bind(book, record, request):
    r = record["hit"]
    ensure(book.source["edition"]==r["edition"],"wrong_book")
    p = book.pages[r["page"]-1]
    ensure((p.key,p.checksum)==(r["pk"],r["checksum"]),"stale_page")
    def locate(a,b):
        ensure(r["start"]<=a<b<=r["end"],"offset")
        return book.evidence([(p.number,a,b)])
    line = locate(r["start"],r["end"])
    text, = book.verify(line)
    ensure(digest(text)==r["line"] and r["marks"]==cues.signals(text,r["start"]) and
           record["signals"]==sorted({cues.ROLES[i] for i,_,_ in r["marks"]}) and
           record["purpose"] in ROLES and r["matches"],"changed_reading")
    mentions = []
    for word,a in r["matches"]:
        ref = locate(a,a+len(word))
        ensure(book.verify(ref)==[word],"changed_mention")
        mentions.append(ref)
    signs = [dict(kind=cues.ROLES[i],ref=locate(a,b)) for i,a,b in r["marks"]]
    return dict(id=digest([VERSION,request,line["id"],record["purpose"]]), kind="reading_context",
                purpose=record["purpose"],line=line,mentions=mentions,signs=signs,
                state="unreviewed",source="revision_page",publication_eligible=False)


def expand(user, data, anchors, check, *, open_book=None):
    def authorize():
        check()
        ensure(live_scope(user,data["editions"])==data["scope"],"scope_changed")
    authorize()
    _,statuses,items = data["scope"]
    allowed = {v["edition"]:v for v in items}
    output = []
    for record in select(data,anchors):
        check()
        item = allowed[record["hit"]["edition"]]
        book = (authorized_volume(item,statuses,check,raw_only=True) if open_book is None
                else open_book(item,statuses,check))
        ensure(all(book.source[k]==v for k,v in item.items()), "changed_book")
        output.append(bind(book,record,data["fingerprint"]))
    authorize()
    return output
