"""Reconcile two readings of one passage without converting agreement into authority."""
from ..academic_links import ResearchLinks
from ..academic_reading import digest, ensure
from . import source_reading as sr, speech_evidence as speech


def bind(book, proof, packet, raw, model, key, people):
    result=sr.project(book,proof,packet,raw,model,key,people=people)
    selected=packet["people"].get(raw["speaker"],"")
    frames=speech.inspect(book,proof,packet["people"].values(),draft=dict(raw,speaker=selected))
    base=dict(kind="reading_reply",state="machine_candidate",parents=[],refs=[proof["id"]],
              input=key,reply=digest(raw),unit=result["unit"]["id"] if result["unit"] else None)
    base["id"]=digest(base)
    nodes=[base]
    sources={proof["id"]:proof}
    for row in frames:
        refs={label:ref["id"] for label,ref in row["evidence"].items()}
        sources.update((r["id"],r) for r in row["evidence"].values())
        name,=book.verify(row["evidence"]["speaker"])
        # A speaker by spelling is neither an entity resolution nor a verified stance.
        if len(frames)>1:
            status="multiple"
        elif name not in packet["people"].values():
            status="unnamed"
        elif not selected:
            status="omitted"
        else:
            status="same_text" if name==selected else "different"
        nodes.append(dict(id=row["id"],kind="speech_location",state="machine_candidate",
                          refs=list(dict.fromkeys([proof["id"],*refs.values()])),parents=[]))
        review=dict(kind="speech_review",state="machine_draft",refs=[proof["id"]],
                    parents=[base["id"],row["id"]],spans=refs,comparison=status,
                    flags=row["flags"],confirmed=False,publication_eligible=False,retrieval_eligible=False)
        nodes.append(dict(review,id=digest(review)))
    return dict(output=result,records=nodes,proofs=sources)


def reviews(book, linked, *, withdrawn=()):
    for key,proof in linked["proofs"].items():
        ensure(key==proof["id"],"different_proof")
        book.verify(proof)
    graph=ResearchLinks(linked["records"],linked["proofs"],withdrawn=withdrawn)
    return graph.collection(kind="speech_review")
