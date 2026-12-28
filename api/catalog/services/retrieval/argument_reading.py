"""Account for text beyond a search hit. Adjacency and repeated terminology are reading aids only."""
from bisect import bisect_right
from collections import defaultdict

from ..academic_reading import digest, ensure
from . import scholarly_context as ctx
from .report_wiki import ambiguous_forms, spelling_key


WIDTH=340
ROLES=("definition","condition","objection","revision","note","negation","reported","method")


def surroundings(book,proof):
    """Keep the exact focus unchanged. Never join text through a blank page or hide a page margin."""
    book.verify(proof)
    segments=proof["segments"]
    left,right=segments[0],segments[-1]
    n,a=left["page_number"],left["start"]
    m,b=right["page_number"],right["end"]
    rows=[]
    gaps=[]
    def add(role,page,start,end):
        if page.text[start:end].strip():
            rows.append((role,book.evidence([(page.number,start,end)])))
        elif not page.text.strip():
            gaps.append(page.number)
    if n>1 and a<WIDTH:
        page=book.pages[n-2]
        add("before",page,max(0,len(page.text)-WIDTH),len(page.text))
    add("before",book.pages[n-1],max(0,a-WIDTH),a)
    rows.append(("focus",proof))
    page=book.pages[m-1]
    add("after",page,b,min(len(page.text),b+WIDTH))
    if m<len(book.pages) and len(page.text)-b<WIDTH:
        page=book.pages[m]
        add("after",page,0,min(len(page.text),WIDTH))
    return rows,gaps


def verify_reading(book, proof, resolve, check):
    """Recheck long reading windows through the unchanged 20-anchor reader contract."""
    texts = book.verify(proof)
    segments = proof["segments"]
    for offset in range(0, len(segments), 20):
        check()
        part = book.evidence([(s["page_number"], s["start"], s["end"])
                              for s in segments[offset:offset+20]])
        result = resolve(part)
        ensure(result["proof"] == part["id"] and result["source_status"] == "available",
               "wrong_reader_ref")
    check()
    return texts


def overlaps(segments,page,a,b):
    return any(s["page_number"]==page and a<s["end"] and b>s["start"] for s in segments)


class Outline:
    """Same cut convention as Volume.windows, including coincident headings."""
    def __init__(self, book):
        starts = {(h["page"], h["start"]): h for h in book.headings}
        self.positions = sorted(starts)
        self.sections = [starts[key] for key in self.positions]

    def locate(self, page, start, end):
        i = bisect_right(self.positions, (page, start))
        j = bisect_right(self.positions, (page, end-1))
        if i != j:
            return None, "跨分节处，归属待核"
        if not i:
            return None, "分节未定"
        h = self.sections[i-1]
        kind = {"provisional":"页眉推测", "observed":"正文识别"}.get(h["kind"], "文档结构")
        title = (h.get("title") or "").strip() or "未题名"
        return h["id"], f'{kind} · {title}（起于 PDF 第 {h["page"]} 页）'


class ArgumentIndex:
    """A per-volume view of the existing guide, with no additional text or model index."""
    def __init__(self,book,guide,index,check):
        ensure(guide["protocol"]==ctx.PROTOCOL and guide["classification"]=="navigation_only"
               and guide["source"]==book.source and guide["snapshot"]==book.snapshot
               and guide["lexicon"]==index.fingerprint,"stale_guide")
        self.book=book
        self.outline=Outline(book)
        self.entries=index.entries
        self.by_page=defaultdict(list)
        self.by_target=defaultdict(list)
        self.cues={}
        ambiguous=ambiguous_forms(self.entries)
        self.targets={k:(entry["kind"],entry["target"]) for k,entry in self.entries.items()
                      if spelling_key(entry["term"]) not in ambiguous}
        for n,uid,checksum,row in ctx.browse(guide["pages"],"any",None,check):
            page=book.pages[n-1]
            ensure((page.number,page.key,page.checksum)==(n,uid,checksum),"stale_page")
            a,b,marks,forms=row
            if forms:
                self.by_page[n].append(row)
            if not any(ctx.ROLES[k] in ROLES for k,_,_ in marks):
                continue
            addr=(n,a,b)
            ensure(addr not in self.cues,"duplicate_sentence")
            self.cues[addr]=row
            for key,x,y in forms:
                if y<=b and key in self.targets:
                    self.by_target[self.targets[key]].append((addr,key,x,y))

    def terms(self,proof):
        """Only complete, visible terms inside the selected text may start an alias search."""
        self.book.verify(proof)
        found=defaultdict(list)
        for s in proof["segments"]:
            n=s["page_number"]
            page=self.book.pages[n-1]
            for row in self.by_page[n]:
                for key,x,y in row[3]:
                    if key in self.targets and s["start"]<=x<y<=s["end"]:
                        ctx.verify_row(page.text,row,self.entries)
                        found[self.targets[key]].append((n,key,x,y))
        return found

    def destinations(self,proof,check,*,literal="",role="any"):
        """Complete, ordered list. A reader-specified literal is not expanded to aliases."""
        source=self.book.verify(proof)
        ensure(role in ("any",*ROLES) and type(literal) is str and len(literal)<=160
               and (not literal or (literal.strip() and any(literal in s for s in source))),"outside_focus")
        found=defaultdict(list)
        if literal:
            for i,addr in enumerate(self.cues):
                if i%128==0:
                    check()
                n,a,b=addr
                start=self.book.pages[n-1].text.find(literal,a,b)
                if start>=0:
                    found[addr].append((None,start,start+len(literal)))
        else:
            for target in self.terms(proof):
                for addr,key,x,y in self.by_target.get(target,()):
                    found[addr].append((key,x,y))
        # A sentence partially covered by the hit is local context, not a second citation.
        for i,addr in enumerate(sorted(found)):
            if i%64==0:
                check()
            n,a,b=addr
            row=self.cues[addr]
            if overlaps(proof["segments"],n,a,b) or not ctx.matches(row,role,None):
                continue
            yield addr,found[addr]

    def read(self,proof,entry,*,literal=""):
        """Bind both ends of a reading link, including the actual cue and the raw matching form."""
        source=self.book.verify(proof)
        (n,a,b),forms=entry
        row=self.cues[n,a,b]
        page=self.book.pages[n-1]
        ctx.verify_row(page.text,row,self.entries)
        ensure(forms and not overlaps(proof["segments"],n,a,b),"not_another_passage")
        selected={} if literal else self.terms(proof)
        matches=[]
        for key,x,y in forms:
            text=page.text[x:y]
            ensure(a<=x<y<=b,"split_mention")
            if literal:
                ensure(key is None and text==literal and any(literal in s for s in source),"foreign_literal")
                original=[literal]
            else:
                ensure([key,x,y] in row[3] and key in self.targets and self.targets[key] in selected,
                       "different_object")
                original=list(dict.fromkeys(self.book.pages[p-1].text[u:v]
                                             for p,_,u,v in selected[self.targets[key]]))
            matches.append(dict(source=original,word=text,key=key,start=x,end=y))
        ref=self.book.evidence([(n,a,b)])
        cues=[dict(role=ctx.ROLES[k],text=page.text[x:y],start=x,end=y)
              for k,x,y in row[2] if ctx.ROLES[k] in ROLES]
        return dict(id=digest(["argument-reading-1",proof["id"],ref["id"],matches,cues]),
                    source=proof["id"],reference=ref,matches=matches,cues=cues,
                    state="unreviewed",retrieval_eligible=False,publication_eligible=False)


def passage_links(index, check, *, withdrawn=()):
    """Build an editor's virtual term dossier in one pass, without pairing every two passages.

    A cue has its own evidence. Withdrawing a note cue must not erase an independently
    evidenced condition, even when both occur in the same sentence. No inference edges.
    """
    from ..academic_links import ResearchLinks
    records = []
    proofs = set()
    book = index.book

    def source(n, a, b):
        ref = book.evidence([(n, a, b)])
        proofs.add(ref["id"])
        return ref["id"]

    seen = set()
    for i, ((n, a, b), row) in enumerate(index.cues.items()):
        if i % 128 == 0:
            check()
        forms = [(key, x, y) for key, x, y in row[3] if y <= b and key in index.targets]
        if not forms:
            continue
        ctx.verify_row(book.pages[n-1].text, row, index.entries)
        group, _ = index.outline.locate(n, a, b)
        sentence = source(n, a, b)
        signals = [(ctx.ROLES[k], x, y, source(n, x, y)) for k, x, y in row[2] if ctx.ROLES[k] in ROLES]
        for key, x, y in forms:
            kind, target = index.targets[key]
            term = source(n, x, y)
            mention = digest(["mention", term, key])
            if mention not in seen:
                records.append(dict(id=mention, kind="mention", state="machine_candidate",
                                    target_kind=kind, target=target, term=key, refs=[term], parents=[],
                                    edition=book.source["edition"], group=group, span=[n,x,y]))
                seen.add(mention)
            for role, left, right, cue in signals:
                uid = digest(["passage-cue-1", mention, kind, target, sentence, role, cue])
                records.append(dict(id=uid, kind="passage_cue", state="machine_candidate",
                                    edition=book.source["edition"], group=group, term=key,
                                    target_kind=kind, target=target, role=role, span=[n,a,b],
                                    trigger=[left,right], refs=[sentence,cue], parents=[mention],
                                    retrieval_eligible=False, publication_eligible=False))
    return ResearchLinks(records, proofs, withdrawn=withdrawn)
