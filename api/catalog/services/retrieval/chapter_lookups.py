"""Look up remote, source-bound wording from an interpretation's direct evidence.

Input books and notebooks must have been reopened for this principal. Only
positions and identities leave the builder. No question, paraphrase or model
speaker label can introduce a search form or certify a relationship.
"""
from collections import Counter,defaultdict
from dataclasses import dataclass

from ..academic_links import ResearchLinks
from ..academic_reading import digest,ensure
from . import ordered_recall as literal, reading_queue as rq, scholarly_context as cues

VERSION="chapter-lookups-2"
narrow=literal.oc.clauses.cn.narrow


@dataclass
class Origin:
    book: object
    view: object
    record: dict
    unit: dict
    supports: dict
    run: int
    chapter: dict
    title: dict | None


def body_start(book,ref,title):
    """Subtract only the mapped title. A single OCR sentence often includes the next paragraph."""
    if not title:
        return 0
    book.verify(title)
    heading,=title["segments"]
    first=ref["segments"][0]
    if first["page_id"]!=heading["page_id"]:
        return 0
    ensure(first["start"]>=heading["start"],"before_heading")
    return max(0,heading["end"]-first["start"])


def homes(atlas,queue):
    units=rq.sequence.groups(atlas)
    ensure(queue["version"]==rq.VERSION and queue["atlas"]==digest(atlas)
           and queue["units"]==digest(units) and len(queue["runs"])==len(atlas["runs"]),"wrong_outline")
    return {r:u for u in units for r in u["runs"]}


def origins(book,atlas,queue,records,view):
    """Use the bound primary clauses from the replayed notebook, including all distinct readings."""
    chapters=homes(atlas,queue)
    jobs={p["input"]:(i,p) for i,run in enumerate(queue["runs"]) for p in run["packets"]}
    ensure(book.snapshot==atlas["snapshot"]==queue["snapshot"] and
           view.editions=={book.source["edition"]:book.source["revision"]},"wrong_volume")
    for record in records:
        r,job=jobs[record["source"]["initial"]]
        ensure(job["start"]<=record["start"]<record["stop"]<=job["stop"]
               and record["id"]==digest({k:v for k,v in record.items() if k!="id"}),"rebound_record")
        for entry in record["entries"]:
            unit=entry["unit"]
            uid=unit["id"]
            ensure(uid in view.notes and all(view.graph.nodes[uid][k]==v for k,v in unit.items())
                   and unit["protocol"]==literal.oc.VERSION and unit["state"]=="machine_candidate" and
                   unit.get("owner") is None and unit["approval"]=="unreviewed" and
                   not any(unit[k] for k in ("publication_eligible","speaker_verified","retrieval_eligible")),
                   "wrong_draft")
            primary={x["ref"]["id"]:x for x in entry["selected"] if x["role"]=="supports"}
            ensure(primary and primary.keys()=={e["ref"]["id"] for e in unit["evidence"]
                   if e["role"]=="supports"} and all(view.proofs[k]==v["ref"] for k,v in primary.items()),
                   "missing_basis")
            yield Origin(book,view,record,unit,primary,r,chapters[r],atlas["runs"][r].get("title"))


def forms(text,known):
    """Verified spellings can be short. Other probes start at four Han characters or one whole word."""
    for match in literal.TOKEN.finditer(text):
        token=match.group()
        if token.isascii():
            if (len(token)>=5 or token in known) and token.casefold() not in literal.FILLER:
                if (match.start() and text[match.start()-1].isascii() and text[match.start()-1].isalnum()
                    or match.end()<len(text) and text[match.end()].isascii() and text[match.end()].isalnum()):
                    continue
                yield token,match.start(),match.end()
            continue
        for i in range(match.start(),match.end()-1):
            for size in (2,3,4):
                if i+size>match.end():
                    break
                word=text[i:i+size]
                if (size==4 or word in known) and word not in literal.FILLER:
                    yield word,i,match.end()


class Index:
    """Keep a small in-memory index of evidence for the current job, never a second book index."""
    def __init__(self,origins,entries):
        self.origins={}
        self.known={v["term"] for v in entries if v["kind"]!="work" and
                    v["trust"] in ("authoritative","verified")}
        self.postings=defaultdict(list)
        for src in origins:
            uid=src.unit["id"]
            ensure(uid not in self.origins,"repeat")
            self.origins[uid]=src
            for key,p in src.supports.items():
                text="".join(src.book.verify(p["ref"]))
                off=body_start(src.book,p["ref"],src.title)
                for word,a,end in forms(text[off:],self.known):
                    self.postings[word].append((uid,key,text,off+a,off+end))

    def find(self,text):
        # Extend through matching characters only inside both lexical spans.
        best={}
        for word,b,limit in forms(text,self.known):
            for uid,key,original,a,end in self.postings.get(word,()):
                size=len(word)
                while a+size<end and b+size<limit and text[b+size]==original[a+size]:
                    size+=1
                phrase=text[b:b+size]
                if not literal.terms(phrase).keys()-literal.FILLER:
                    continue
                quality=(size,int(phrase in self.known),-b,-a)
                if uid not in best or quality>best[uid][0]:
                    best[uid]=(quality,key,a,b,size)
        return best


def location(src,book,r,chapter,n):
    if src.book.source["edition"]!=book.source["edition"]:
        return "edition" if src.book.source["work"]==book.source["work"] else "across"
    ensure(src.book.snapshot==book.snapshot,"stale_revision")
    if r==src.run:
        a,b=src.record["start"],src.record["stop"]
        if a-10<=n<b+10:
            return None
        return "earlier" if n<a else "later"
    if chapter["id"]==src.chapter["id"]:
        return "section"
    return "chapter" if chapter["kind"]==src.chapter["kind"]=="chapter" else "separate"


def positions(lines,n):
    """Never borrow a sentence from another section or from beyond a gap."""
    return [i for i in range(max(0,n-1),min(len(lines),n+2)) if lines[i].stream==lines[n].stream]


def in_body(book,line,title,index):
    text="".join(book.verify(line))
    offset=body_start(book,line,title)
    content=text[offset:]
    hits={uid:(score,k,a,offset+b,size) for uid,(score,k,a,b,size) in index.find(content).items()}
    return text,hits,cues.signals(content,offset) if hits else []


def scan(book,plan,atlas,queue,index,check):
    """One volume pass. One lead per draft, location class and cue, with ties in reading order."""
    rq.anchors(book,plan,atlas)
    chapters=homes(atlas,queue)
    chosen={}
    stats=Counter()
    for r,chapter in chapters.items():
        check()
        rows=rq.reopen(book,plan,atlas,queue,r,queue["model"],check)
        for n,line in enumerate(rows):
            if n%64==0:
                check()
            stats.update(lines=1)
            if not line.signals:
                continue
            _,found,markers=in_body(book,line.proof,atlas["runs"][r].get("title"),index)
            if not found:
                continue
            for uid,(quality,key,a,b,size) in found.items():
                src=index.origins[uid]
                where=location(src,book,r,chapter,n)
                if not where:
                    continue
                for t,left,right in markers:
                    if left<b+size and b<right:
                        continue
                    category=cues.ROLES[t]
                    stats.update(matches=1)
                    group=(uid,where,category)
                    if group in chosen and chosen[group][0]>=quality:
                        continue
                    nearby=positions(rows,n)
                    point=dict(run=r,n=n,location=where,kind=category,unit=uid,basis=key,
                               span=[a,b,size],listed=bool(quality[1]),cue=[left,right],
                               context=[[i,rows[i].proof["id"]] for i in nearby])
                    chosen[group]=(quality,point)
    ensure(stats["lines"]==queue["counts"]["lines"],"missing_lines")
    results=defaultdict(list)
    for (uid,_,_),(_,hit) in sorted(chosen.items()):
        results[index.origins[uid].unit["edition"]].append(hit)
    return dict(snapshot=book.snapshot,atlas=queue["atlas"],counts=dict(stats),by_origin=dict(results))


def rebound(book,plan,atlas,queue,index,data,check):
    """Re-read only the chosen runs. The caller supplies a digest-checked table, never user rows."""
    rq.anchors(book,plan,atlas)
    chapters=homes(atlas,queue)
    ensure(data["snapshot"]==book.snapshot and data["atlas"]==queue["atlas"],"changed_table")
    sources={s.unit["edition"] for s in index.origins.values()}
    groups=defaultdict(list)
    for ed in sorted(sources):
        for hit in data["by_origin"].get(ed,[]):
            ensure(index.origins[hit["unit"]].unit["edition"]==ed,"wrong_origin")
            groups[hit["run"]].append(hit)
    seen=set()
    for r in sorted(groups):
        check()
        rows=rq.reopen(book,plan,atlas,queue,r,queue["model"],check)
        last=None
        for hit in sorted(groups[r],key=lambda v:(v["n"],v["unit"],v["kind"])):
            n=hit["n"]
            ensure(type(n) is int and 0<=n<len(rows),"bad_sentence")
            if n!=last:
                line=rows[n].proof
                text,matches,signals=in_body(book,line,atlas["runs"][r].get("title"),index)
                marks={cues.ROLES[t]:[a,b] for t,a,b in signals}
                neighbors=[(i,rows[i].proof) for i in positions(rows,n)]
                last=n
            uid=hit["unit"]
            src=index.origins[uid]
            where=location(src,book,r,chapters[r],n)
            kind=hit["kind"]
            group=(uid,where,kind)
            ensure(where and where==hit["location"] and group not in seen and uid in matches and
                   hit["context"]==[[i,ref["id"]] for i,ref in neighbors] and
                   kind in marks and marks[kind]==hit["cue"],"changed_route")
            seen.add(group)
            score,key,a,b,size=matches[uid]
            left,right=marks[kind]
            ensure(key==hit["basis"] and hit["span"]==[a,b,size] and
                   hit["listed"] is bool(score[1]) and (left>=b+size or right<=b),"changed_word")
            direct=src.supports[key]
            word=narrow(src.book,direct["ref"],a,a+size)
            other=narrow(book,line,b,b+size)
            signal=narrow(book,line,left,right)
            ensure("".join(src.book.verify(word))=="".join(book.verify(other))==text[b:b+size],
                   "changed_letters")
            points=dict(basis=direct["ref"],parent=direct["parent"],word=word,
                        other=other,signal=signal,line=line)
            points.update({("before" if i<n else "after"):ref for i,ref in neighbors if i!=n})
            for ref in (points["parent"],points["basis"]):
                src.book.verify(ref)
            refs=list(dict.fromkeys([p["id"] for p in points.values()]))
            node=dict(kind="reading_comparison",protocol=VERSION,origin=uid,target=line["id"],
                      parents=[src.view.notes[uid]],edition=book.source["edition"],refs=refs,
                      source_record=src.record["id"],origin_group=src.chapter["id"],group=chapters[r]["id"],
                      direction=where,cue=kind,listed=hit["listed"],state="machine_candidate",
                      speaker_verified=False,meaning="unverified",approval="unreviewed",
                      retrieval_eligible=False,publication_eligible=False,
                      flags=sorted(set(src.chapter["flags"]+chapters[r]["flags"]+list(rows[n].flags))))
            yield dict(node,id=digest(node)),points


def graph(index,book,pairs,*,withdrawn=()):
    """A target can be shared. Withdrawal never transfers to unrelated interpretations."""
    off=set(withdrawn)
    nodes,proofs={},{}
    def hidden(volume):
        return volume.snapshot in off or any(volume.source.get(k) in off for k in
                                             ("work","asset","edition","rev","revision","scope"))
    if hidden(book):
        return ResearchLinks([],[])
    loaded=set()
    for node,points in pairs:
        src=index.origins[node["origin"]]
        if hidden(src.book):
            continue
        ensure(node["id"]==digest({k:v for k,v in node.items() if k!="id"}) and node["protocol"]==VERSION
               and node["parents"]==[src.view.notes[node["origin"]]] and node["source_record"]==src.record["id"]
               and node["target"]==points["line"]["id"] and node["edition"]==book.source["edition"]
               and node["refs"]==list(dict.fromkeys(p["id"] for p in points.values()))
               and not any(node[k] for k in ("speaker_verified","retrieval_eligible","publication_eligible"))
               and node["meaning"]=="unverified","invalid_lead")
        if src.book.snapshot not in loaded:
            nodes.update(src.view.graph.nodes)
            proofs.update(src.view.proofs)
            loaded.add(src.book.snapshot)
        info=src.record["source"]
        if node["group"] in off:
            continue
        if off.intersection([src.record["id"],src.chapter["id"],
                             *(info.get(k) for k in ("retry_of","input","response","initial","initial_response"))]):
            off.add(src.unit["id"])
            continue
        for field,ref in points.items():
            (src.book if field in ("word","basis","parent") else book).verify(ref)
            proofs[ref["id"]]=ref
        nodes[node["id"]]=node
    for k,ref in proofs.items():
        if any(s["page_id"] in off for s in ref["segments"]):
            off.add(k)
    return ResearchLinks(list(nodes.values()),proofs,withdrawn=off)
