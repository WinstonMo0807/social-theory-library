"""Read interpretations against one original passage without voting or merging statements."""
from collections import defaultdict
from types import SimpleNamespace

from ..academic_reading import digest, ensure
from . import ordered_review as review, review_cues, argument_paths

VERSION = "argument-comparison-1"
oc = review.oc


def basis_change(before, after, parents):
    """Compare clause IDs, then look up sentence boundaries. Empty and unchecked differ."""
    initial=set(before)
    ensure(initial and initial<=parents.keys(),"missing_basis")
    if after is None:
        return "unchecked"
    current=set(after)
    ensure(current<=parents.keys(),"missing_clause")
    if not current:
        return "unsupported"
    if initial==current:
        return "same"
    if initial<=current:
        return "added"
    if initial & current:
        return "partial"
    first={parents[i] for i in initial}
    second={parents[i] for i in current}
    if second<=first:
        return "within"
    return "mixed" if first & second else "other"


def compare(book,record,view,opinions,withdrawn=()):
    """After authorization, oc.replay and review.reopen, retain each proposal and both readings."""
    off=set(withdrawn)
    ensure(view.editions=={book.source["edition"]:book.source["revision"]},"wrong_volume")
    restored=oc.project(book,[record],off)
    if not restored.notes or book.snapshot in off:
        return None
    coverage=[row["id"] for row in record["coverage"]]
    context=record["context"]
    ids=[ref["id"] for ref in context]
    ensure(coverage and len(ids)==len(set(ids)) and coverage[0] in ids,"wrong_context")
    start=ids.index(coverage[0])
    end=start+len(coverage)
    ensure(start<=1 and 0<=len(ids)-end<=1 and ids[start:end]==coverage and
           len(coverage)==record["stop"]-record["start"],"wrong_interval")
    _,parts=oc.clauses.sections(book,[SimpleNamespace(proof=r) for r in context[start:end]])
    parents={ref["id"]:parent["id"] for _,ref,parent in parts.values()}
    ensure(len(parts)==len(parents) and set(parents.values())==set(coverage),"unbound_sentence")
    if off.intersection(parents):
        return None
    clauses=list(parents)
    refs={r["id"]:r for r in context}
    refs.update({r["id"]:r for _,r,_ in parts.values()})
    proposals={}
    uses=defaultdict(list)
    for entry in record["entries"]:
        unit=entry["unit"]
        uid=unit["id"]
        if uid not in restored.notes or restored.notes[uid] in off:
            continue
        ensure(uid not in proposals and view.notes.get(uid)==restored.notes[uid] and
               all(view.graph.nodes[uid][k]==v for k,v in unit.items()),"different_block")
        first={p["ref"]["id"]:p["role"] for p in entry["selected"]}
        ensure(len(first)==len(entry["selected"]) and first.keys()<=parents.keys()
               and all(parents[p["ref"]["id"]]==p["parent"]["id"] for p in entry["selected"]),"wrong_basis")
        second=opinions.get(uid)
        if second:
            ensure(second["id"]==digest({k:v for k,v in second.items() if k!="id"}) and
                   second["unit"]==uid and second["edition"]==unit["edition"] and second["model"]==unit["model"]
                   and second["state"]=="machine_recheck" and second["approval"]=="unreviewed"
                   and not any(second[k] for k in ("speaker_verified","publication_eligible","retrieval_eligible"))
                   and {record["id"],uid}<=set(second["dependencies"]),"different_review")
            if second["id"] in off or off.intersection(second["dependencies"]):
                second=None
        later={}
        if second:
            ensure(len(second["rows"])==len(clauses),"missing_comparison")
            for k,row in zip(clauses,second["rows"],strict=True):
                ensure(row["ref"]==refs[k] and row["parent"]==refs[parents[k]]
                       and row["previous"]==first.get(k) and row["role"] in review.ROLES,"shifted_clause")
                later[k]=row["role"]
        before=[k for k in clauses if first.get(k)=="supports"]
        after=[k for k in clauses if later.get(k)=="supports"] if second else None
        for k in clauses:
            if k in first or later.get(k) in ("supports","qualifies","opposes","revises","exception","illustrates"):
                uses[k].append(uid)
        proposals[uid]=dict(block=view.notes[uid],before=before,after=after,
            movement=basis_change(before,after,parents),roles=[[first.get(k),later.get(k)] for k in clauses],
            review=second["id"] if second else None,flags=second["flags"] if second else [],
            voice=second["suggested_voice"] if second else None,
            speaker_line=any(r["speaker"] for r in second["rows"]) if second else False,
            scope_line=any(r["scope"] for r in second["rows"]) if second else False)
    if not proposals:
        return None
    # Neighbouring words are invitations to check, not proposed links to other claims.
    markers=defaultdict(list)
    for cue in review_cues.check_words(book,record):
        if not off.intersection((cue["id"],cue["ref"]["id"])):
            markers[cue["parent"]].append([cue["kind"],cue["ref"]["id"]])
            refs[cue["ref"]["id"]]=cue["ref"]
    data=dict(protocol=VERSION,snapshot=book.snapshot,record=record["id"],edition=book.source["edition"],
              sentences=coverage,clauses=clauses,parents=parents,context=ids,proposals=proposals,
              shared={k:v for k,v in uses.items() if len(v)>1},markers=dict(markers),
              state="machine_draft",approval="unreviewed",publication_eligible=False,
              retrieval_eligible=False,speaker_verified=False)
    return dict(data,id=digest(data)),refs


def passages(book,plan,atlas,queue,records,view,opinions,check,withdrawn=()):
    """Attach at most three complete neighbours on each side, without crossing gaps or headings."""
    jobs={p["input"]:(i,p) for i,job in enumerate(queue["runs"]) for p in job["packets"]}
    current=None
    off=set(withdrawn)
    for record in records:
        check()
        r,packet=jobs[record["source"]["initial"]]
        if current!=r:
            lines=oc.progress.rq.reopen(book,plan,atlas,queue,r,queue["model"],check)
            current=r
        a,b=record["start"],record["stop"]
        ensure(packet["start"]<=a<b<=packet["stop"] and
               oc.cr.context(book,lines,a,b)[1]==record["context"] and
               [row.proof["id"] for row in lines[a:b]]==[x["id"] for x in record["coverage"]],"wrong_passage")
        page=compare(book,record,view,opinions,off)
        if not page:
            continue
        data,refs=page
        left,right=argument_paths.positions(lines,a,b,3)
        near=[]
        for indices in (range(a-1,left-1,-1),range(b,right)):
            for i in indices:
                ref=lines[i].proof
                if ref["id"] in off or any(s["page_id"] in off for s in ref["segments"]):
                    break
                book.verify(ref)
                refs[ref["id"]]=ref
                near.append([i-a if i<a else i-b+1,ref["id"]])
        yield data,refs,sorted(near)
