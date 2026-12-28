"""Bounded excursions from an original statement. Never cross an editorial gap or a title."""
from bisect import bisect_left
from dataclasses import dataclass

from ..academic_links import ResearchLinks
from ..academic_reading import digest,ensure
from . import argument_ranges as spans,ordered_recall as literal

VERSION="argument-paths-1"
DISTANCES=(0,1,3,5,10)


@dataclass
class Passage:
    source: dict
    row: dict
    frames: list
    turns: list
    points: dict
    node: dict


def excerpt(book,claim,proof):
    """Verify the words at BOTH ends of a jump. A spelling match does not settle its meaning."""
    target="".join(book.verify(proof))
    picked={}
    for evidence in claim["evidence"]:
        if evidence["role"]!="supports":
            continue
        ref=evidence["ref"]
        text="".join(book.verify(ref))
        # Use the existing exact phrase matcher but never the machine question/statement.
        for term,(a,b) in literal.proposals(text,dict(question=target,statement=""),set()).items():
            start=target.find(term)
            if start<0 or term in picked:
                continue
            if term.isascii() and ((start and target[start-1].isascii() and target[start-1].isalpha())
                     or (start+len(term)<len(target) and target[start+len(term)].isascii()
                         and target[start+len(term)].isalpha())):
                continue
            picked[term]=(ref,a,b,start)
    if not picked:
        return {}
    term=min(picked,key=lambda word:(-len(word),word))
    ref,a,b,start=picked[term]
    narrow=spans.speech.notes.narrow
    x=narrow(book,ref,a,b)
    y=narrow(book,proof,start,start+len(term))
    ensure("".join(book.verify(x))==term=="".join(book.verify(y)),"false_shared_term")
    return dict(from_word=x,other_word=y)


def positions(lines,start,end,radius):
    ensure(type(radius) is int and radius in DISTANCES and 0<=start<end<=len(lines),"wrong_interval")
    group=lines[start].stream
    ensure(all(row.stream==group for row in lines[start:end]),"gap")
    left,right=start,end
    while left>0 and start-left<radius and lines[left-1].stream==group:
        left-=1
    while right<len(lines) and right-end<radius and lines[right].stream==group:
        right+=1
    return left,right


def passage(book,entry,lines,i,a,b,r,ref,frames,turns):
    u=entry["unit"]
    signed=i-a if i<a else i-b+1 if i>=b else 0
    ensure(ref==lines[i].proof and len(frames)+len(turns)>0,"wrong_line")
    bridge=lines[min(i,a):max(i+1,b)]
    ensure(all(row.stream==lines[a].stream for row in bridge),"broken_trail")
    points={p["ref"]["id"]:p["ref"] for p in entry["selected"]}
    points.update({ln.proof["id"]:ln.proof for ln in bridge})
    edges={}
    signals=[]
    for description,fragments in frames:
        signals.append(description["id"])
        points.update({v["id"]:v for v in fragments.values()})
    for turn,parts in turns:
        turn_id=spans.speech.record_id(book,ref,turn)
        signals.append(turn_id)
        points.update({v["id"]:v for v in parts.values()})
        for evidence in entry["selected"]:
            if evidence["parent"]==ref:
                edges.setdefault(turn_id,[]).append([evidence["ref"]["id"],
                    spans.speech.clip_relation(book,ref,evidence["ref"],turn)])
    shared=excerpt(book,u,ref) if signed else {}
    points.update({v["id"]:v for v in shared.values()})
    source=dict(kind="reading_context",protocol=VERSION,edition=ref["edition"],target=ref["id"],
                parents=[u["id"]],refs=sorted(points),signals=signals,relation_to_words=edges,
                bridge=[line.proof["id"] for line in bridge],
                state="machine_candidate",approval="unreviewed",meaning="unverified",speaker_verified=False,
                publication_eligible=False,retrieval_eligible=False,run=r,ordinal=i,distance=signed,
                shared={k:v["id"] for k,v in shared.items()},
                discourse_pointer=bool(spans.ANAPHORA.search("".join(book.verify(ref)))))
    return Passage(u,ref,frames,turns,points,dict(source,id=digest(source)))


def find(book,plan,atlas,queue,voices,forms,table,records,notebook,check,radius=5):
    spans.verify(book,atlas,voices,forms,table)
    ensure(notebook.editions=={book.source["edition"]:book.source["revision"]},"different_volume")
    jobs={p["input"]:(r,p) for r,run in enumerate(queue["runs"]) for p in run["packets"]}
    order=[tuple(row[:2]) for row in table["rows"]]
    ensure(order==sorted(set(order)),"invalid_positions")
    current=-1
    for record in records:
        check()
        ensure(record["source"]["initial"] in jobs and record["id"]==
               digest({k:v for k,v in record.items() if k!="id"}),"wrong_proposal")
        r,p=jobs[record["source"]["initial"]]
        if current!=r:
            current=r
            lines=spans.speech.transitions.rq.reopen(book,plan,atlas,queue,r,queue["model"],check)
        a,b=record["start"],record["stop"]
        ensure(p["start"]<=a<b<=p["stop"] and
               [v["id"] for v in record["coverage"]]==[l.proof["id"] for l in lines[a:b]],"unbound_interval")
        left,right=positions(lines,a,b,radius)
        lo=bisect_left(order,(r,left))
        hi=bisect_left(order,(r,right))
        samples=[]
        for row in table["rows"][lo:hi]:
            check()
            i=row[1]
            ensure(row[0]==r and lines[i].stream==row[2]==lines[a].stream,"outside_stream")
            ref,frames,turns=spans.resolve(book,atlas,voices,forms,row)
            samples.append((i,ref,frames,turns))
        for entry in record["entries"]:
            uid=entry["unit"]["id"]
            ensure(uid in notebook.notes and uid in notebook.graph.nodes and
                   all(notebook.graph.nodes[uid][k]==v for k,v in entry["unit"].items()),"lost_parent")
            for i,ref,frames,turns in samples:
                check()
                yield passage(book,entry,lines,i,a,b,r,ref,frames,turns)


def graph(book,view,items,*,withdrawn=()):
    """Bridge sentences are dependencies as well. A missing intermediate page breaks the jump."""
    off=set(withdrawn)
    if any(book.source.get(k) in off for k in ("edition","rev","revision","work","asset","scope")):
        return ResearchLinks([],[])
    proofs=dict(view.proofs)
    records=dict(view.graph.nodes)
    for item in items:
        n=item.node
        ensure(n["id"]==digest({k:v for k,v in n.items() if k!="id"}) and
               n["parents"]==[item.source["id"]] and n["parents"][0] in view.notes and
               n["refs"]==sorted(item.points) and n["target"]==item.row["id"] and
               n["target"] in n["bridge"] and set(n["bridge"])<=item.points.keys() and
               n["edition"]==book.source["edition"] and n["id"] not in records,"wrong_path")
        if off.intersection(n["signals"]):
            continue
        records[n["id"]]=n
        proofs.update(item.points)
    for uid,ref in proofs.items():
        ensure(uid==ref["id"],"mismatched_proof")
        book.verify(ref)
        if any(s["page_id"] in off for s in ref["segments"]):
            off.add(uid)
    return ResearchLinks(list(records.values()),proofs,withdrawn=off)
