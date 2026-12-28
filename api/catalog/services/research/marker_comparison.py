"""Expose STL's pre-existing literal clues on a selected reading, without assigning a speaker."""
from ..academic_reading import digest,ensure
from ..retrieval import argument_ranges as ranges
from . import reading_markers as marks

speech = ranges.speech
VERSION = "marker-comparison-1"


def spans(text,forms):
    for turn in speech.turns(text,forms):
        pieces = turn["spans"]
        # A verb alone cannot locate the person. Keep denials and recipients visible in the span.
        if "actor" not in pieces:
            continue
        start = min(pieces[k][0] for k in ("title","actor","verb") if k in pieces)
        end = max(pieces[k][1] for k in ("actor","verb"))
        yield "speech",start,end,turn["kind"],turn["issues"]
    for row in ranges.parse(text):
        if row["kind"] not in ("condition","restriction","exception"):
            continue
        fields = row["fields"]
        if "left" in fields:
            start = fields["mark"][0]
            end = fields["link"][1] if row["kind"]=="exception" else fields["left"][1]
        else:
            start,end = fields["extent"]
        yield "condition",start,end,row["kind"],row["issues"]


def matching(book,record,forms,machine=None,*,withdrawn=()):
    _,refs,deps = marks.prepare(book,record,withdrawn=withdrawn)
    by_ref = {ref["id"]:ref for ref in refs}
    if machine is not None:
        ensure(machine["record"]==record["id"] and
               machine["id"]==digest({k:v for k,v in machine.items() if k!="id"}) and
               machine["approval"]=="unreviewed" and machine["version"]==marks.VERSION and
               not any(machine[k] for k in ("retrieval_eligible","speaker_verified","publication_eligible")),
               "different_markers")
        deps.update([machine["id"],*machine["dependencies"],*machine["markers"]])
    cues = {}
    def add(kind,ref,parent,source,category,issues):
        book.verify(ref)
        ensure(parent["id"] in by_ref and by_ref[parent["id"]]==parent and marks.overlaps(parent,ref),
               "outside_focus")
        uid = digest([VERSION,parent["id"],ref["id"],kind])
        row = cues.setdefault(uid,dict(kind=kind,ref=ref,parent=parent["id"],sources=[],uses=[]))
        row["sources"].append([source,category,issues])
        deps.update([ref["id"],uid])
    for parent in refs:
        text = "".join(book.verify(parent))
        for kind,a,b,tag,issues in spans(text,forms):
            ref = speech.notes.narrow(book,parent,a,b)
            ensure("".join(book.verify(ref))==text[a:b],"wrong_cut")
            add(kind,ref,parent,"rule",tag,issues)
    if machine is not None:
        for m in machine["markers"].values():
            add(m["kind"],m["ref"],by_ref[m["parent"]],"model","candidate",[])
    for marker in cues.values():
        for e in record["entries"]:
            local = [p for p in e["selected"] if p["parent"]["id"]==marker["parent"]]
            if local:
                covered = any(marks.overlaps(p["ref"],marker["ref"]) for p in local)
                marker["uses"].append([e["unit"]["id"],"overlap" if covered else "same_sentence"])
    deps.add(forms.lexicon)
    data = dict(version=VERSION,cues=cues,dependencies=sorted(deps),record=record["id"],
                state="machine_candidate",approval="unreviewed",speaker_verified=False,
                retrieval_eligible=False,publication_eligible=False)
    ensure(deps.isdisjoint(withdrawn) and digest(data) not in withdrawn,"withdrawn")
    return dict(data,id=digest(data))
