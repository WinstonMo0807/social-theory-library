"""Return exact language to check, never an inferred speaker or a claim about its applicability."""
from types import SimpleNamespace

from ..academic_reading import digest,ensure
from . import argument_roles,attribution_scope as speech,scholarly_context as cues

VERSION="review-cues-1"
SELECTION_VERSION=digest(["selection-cues-1",VERSION,cues.PROTOCOL,argument_roles.VERSION])
# This local pass checks explicit subject markers only. No names inferred from book or query.
EXPLICIT=SimpleNamespace(people=frozenset(),ambiguous=frozenset())
LABELS={"actor":"主语写法","reported":"转述用语","speaker":"发言用语","condition":"条件用语",
        "negation":"否定用语","objection":"异议用语","revision":"修正用语","note":"注释用语"}


def direct_basis(record):
    """The same block can support competing readings. Count distinct sources separately."""
    ensure(record["id"]==digest({k:v for k,v in record.items() if k!="id"}),"invalid_parent")
    result={}
    for entry in record["entries"]:
        uid=entry["unit"]["id"]
        basis=tuple(sorted(r["ref"]["id"] for r in entry["selected"] if r["role"]=="supports"))
        ensure(basis and uid not in result and len(basis)==len(set(basis)),"invalid_basis")
        result[uid]=basis
    return result


def also_used(bases,uid):
    for other,basis in bases.items():
        if other==uid:
            continue
        overlap=len(set(basis).intersection(bases[uid]))
        if overlap:
            yield other,overlap,basis==bases[uid]


def offsets(text):
    marks={(cues.ROLES[i],a,b) for i,a,b in cues.signals(text,0) if cues.ROLES[i] in LABELS}
    for turn in speech.turns(text,EXPLICIT):
        # A name in an embedded, negated, or otherwise uncertain speech frame is unsafe here.
        if not turn["issues"] and turn["kind"] in {"named","role"} and "actor" in turn["spans"]:
            marks.add(("actor",*turn["spans"]["actor"]))
    return sorted(marks,key=lambda t:(t[1],t[2],t[0]))


def selection_offsets(text):
    """For detailed review only. Preserve the first trigger and rule order on ties."""
    marks=set(offsets(text))
    for kind,patterns in cues.RULES.items():
        if kind not in LABELS:
            continue
        end=0
        matches=(m.span() for pattern in patterns for m in pattern.finditer(text))
        for a,b in sorted(matches,key=lambda pair:pair[0]):
            if end<=a<b:
                marks.add((kind,a,b))
                end=b
    return sorted(marks,key=lambda t:(t[1],t[2],t[0]))


def selection_gaps(book,parent,selected):
    """Compare one interpretation's clauses with the full sentence in revision coordinates."""
    text="".join(book.verify(parent))
    spans=[]
    for x,y in sorted(argument_roles.interval(book,parent,part) for part in selected):
        if spans and x<=spans[-1][1]:
            spans[-1]=(spans[-1][0],max(y,spans[-1][1]))
        else:
            spans.append((x,y))
    if not spans:  # A sentence suggested for further reading was never excerpted.
        return []
    gaps=[]
    for kind,a,b in selection_offsets(text):
        if any(x<=a and b<=y for x,y in spans):
            continue
        partial=any(x<b and a<y for x,y in spans)
        match=speech.notes.narrow(book,parent,a,b)
        ensure("".join(book.verify(match))==text[a:b],"changed_signal")
        gaps.append(dict(kind=kind,ref=match,parent=parent["id"],coverage="partial" if partial else "outside",
                         speaker_verified=False,retrieval_eligible=False,publication_eligible=False))
    return gaps


def check_words(book,record):
    """Locate markers using the parent sentence, preserving joins and nearby references."""
    ensure(record["id"]==digest({k:v for k,v in record.items() if k!="id"}),"invalid_parent")
    active={row["id"] for row in record["coverage"]}
    notes=[]
    for ref in record["context"]:
        text="".join(book.verify(ref))
        for kind,a,b in offsets(text):
            match=speech.notes.narrow(book,ref,a,b)
            ensure(text[a:b]=="".join(book.verify(match)),"changed_signal")
            row=dict(kind=kind,ref=match,parent=ref["id"],adjacent=ref["id"] not in active,
                     protocol=VERSION,origin=record["id"],meaning="unverified",
                     speaker_verified=False,retrieval_eligible=False,publication_eligible=False)
            notes.append(dict(row,id=digest(row)))
    return notes
