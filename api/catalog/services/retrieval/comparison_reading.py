"""Independent source reading for two questions. No vector calls or generated source text."""
from dataclasses import dataclass

from ..academic_notebook import Notebook
from ..academic_reading import digest,ensure,authorized_volume
from . import argument_return as ar

VERSION = "two-questions-1"
PURPOSE = ("first","second","limits")


@dataclass(frozen=True)
class Comparison:
    word: str
    first: str
    second: str

    def __post_init__(self):
        ar.forms("",[self.word])
        ensure(all(type(v) is str and 1<=len(v)<=160 and v==v.strip() and "\x00" not in v
                   and any(c.isalpha() for c in v) for v in self.prompts)
               and self.first!=self.second,"two_questions")

    @property
    def prompts(self):
        return self.first,self.second

    @property
    def original(self):
        return f"围绕“{self.word}”查找两处原文。"+self.first+" "+self.second


class Candidates:
    """Keep only the best three distinct pages per purpose. At most two can be reserved earlier."""
    def __init__(self,question):
        self.sides = [set(ar.terms(s))-set(ar.terms(question.word)) for s in question.prompts]
        self.keys = self.sides[0]|self.sides[1]
        self.best = {p:{} for p in PURPOSE}
        self.count = 0

    def offer(self,r):
        self.count+=1
        role = {ar.cues.ROLES[i] for i,_,_ in r["marks"]}
        page = (r["edition"],r["page"])
        shared = set(r["shared"])
        for i,purpose in enumerate(PURPOSE):
            if purpose=="limits":
                cues = role & ar.ROLES["limits"]
                if not cues:
                    continue
                score = (len(shared),len(cues))
            else:
                match = shared & self.sides[i]
                distinct = match-self.sides[1-i]
                if not match:
                    continue
                score = (len(distinct),len(match))
            slots = self.best[purpose]
            priority = (*score,r["key"])
            if page not in slots or priority>slots[page][0]:
                slots[page] = (priority,r,sorted(role))
            if len(slots)>3:
                del slots[min(slots,key=lambda p:slots[p][0])]

    def select(self):
        chosen = set()
        for side in PURPOSE:
            slots = self.best[side]
            available = slots.keys()-chosen
            if not available:
                continue
            page = max(available,key=lambda k:slots[k][0])
            chosen.add(page)
            _,row,signals = slots[page]
            yield side,dict(hit=row,signals=signals,purpose="limits" if side=="limits" else "question")


def projection(contexts,books,*,withdrawn=()):
    """Machine reading notes only. No question, model interpretation or putative speaker is exported."""
    nodes = []
    for v in contexts:
        line = v["line"]
        book = books[line["edition"]]
        ensure(v["state"]=="unreviewed" and v["publication_eligible"] is False and
               v["side"] in PURPOSE and len(v["mentions"])==1,"invalid_note")
        text, = book.verify(line)
        s, = line["segments"]
        word, = book.verify(v["mentions"][0])
        at = text.find(word)
        ensure(at>=0 and v["mentions"][0]==book.evidence([(s["page_number"],s["start"]+at,
                                                          s["start"]+at+len(word))]),"substituted_term")
        marks = ar.cues.signals(text,s["start"])
        signs = [dict(kind=ar.cues.ROLES[k],ref=book.evidence([(s["page_number"],a,b)])) for k,a,b in marks]
        ensure(v["signs"]==signs and (v["side"]!="limits" or any(
               item["kind"] in ar.ROLES["limits"] for item in signs)),"substituted_cue")
        evidence = [dict(role="context",ref=line)]
        facets = [dict(sentence=line["id"],ref=v["mentions"][0],kind="literal")]
        facets.extend(dict(item,sentence=line["id"]) for item in signs)
        uid = digest([VERSION,line["id"],v["mentions"][0]["id"],signs])
        nodes.append(dict(id=uid,kind="同词线索",term=word,state="machine_candidate",
                          edition=line["edition"],evidence=evidence,facets=facets,
                          review_flags=["sense_and_voice"],voice="未明",publication_eligible=False,
                          statement="用法和论证作用待核"))
    return Notebook(nodes,books,withdrawn=withdrawn)


def supplement(question,user,editions,anchors,check,*,open_book=None):
    """Read current pages once, never allow a leading excerpt to displace a native candidate."""
    from catalog.models import RevisionPage
    ensure(isinstance(question,Comparison) and type(editions) in (list,tuple) and editions and
           all(type(e) is str for e in editions) and len(anchors)<=3,"input")
    editions = tuple(editions)
    check()
    scope = ar.live_scope(user,editions)
    principal,statuses,items = scope
    allowed = {v["edition"]:v for v in items}
    revisions = {v["rev"]:v for v in items}
    ensure(len(revisions)==len(editions)==len(allowed) and set(editions)==allowed.keys(),"scope")
    for a in anchors:
        ensure(a["edition"] in allowed and (a["asset"],a["revision"])==(
               allowed[a["edition"]]["asset"],allowed[a["edition"]]["rev"]) and a["segments"],
               "wrong_anchor")
    def fresh():
        check()
        ensure(ar.live_scope(user,editions)==scope,"scope_changed")
    fields = ("document_revision_id","page_number","pk","text","content_hash")
    pages = RevisionPage.objects.filter(document_revision_id__in=list(revisions),
             text__contains=question.word).order_by("document_revision_id","page_number")
    candidates = Candidates(question)
    count = matches = 0
    for rev,n,pk,text,checksum in pages.values_list(*fields).iterator(chunk_size=16):
        if count%16==0:
            check()
        count+=1
        item = revisions[str(rev)]
        for r in ar.scan((n,str(pk),text,checksum),item,[question.word],candidates.keys):
            matches+=1
            if not ar.overlap(r,anchors):
                candidates.offer(r)
    fresh()
    stamp = digest([VERSION,principal,items,question.original,anchors])
    books,contexts = {},[]
    for side,record in candidates.select():
        check()
        ed = record["hit"]["edition"]
        item = allowed[ed]
        if ed not in books:
            books[ed] = (open_book(item,statuses,check) if open_book else
                         authorized_volume(item,statuses,check,raw_only=True))
        book = books[ed]
        ensure(all(book.source[k]==v for k,v in item.items()),"changed_book")
        ref = ar.bind(book,record,stamp)
        ensure(book.verify(ref["mentions"][0])==[question.word],"wrong_mention")
        contexts.append(dict(ref,side=side))
    notes = projection(contexts,books)
    ensure(not notes.graph.collection(kind="reading_lead") and len(notes.notes)==len(contexts),"promotion")
    fresh()
    return dict(contexts=contexts,notes=notes,pages=count,matches=matches,eligible=candidates.count,
                request=stamp,unfilled=[v for v in PURPOSE if v not in {r["side"] for r in contexts}])
