"""Keep unresolved questions as private, reversible notes. They never assert a relation."""
from ..academic_reading import digest, ensure
from ..academic_notebook import Notebook
from . import chapter_dialogue as dialogue

VERSION = "chapter-questions-1"


def record(book, left, right, model, answer):
    decision = dialogue.bind(book,left,right,model,answer)
    if decision["status"]=="candidate":
        return None
    raw = answer["reply"]
    if not raw["问题"].strip() or not raw["待核"].strip():
        return None
    places, sources, origins = {}, {}, {}
    for name,line in zip("甲乙",(left,right)):
        point = line.row.proof
        code = raw[name+"据"]
        chosen = None
        if code != "无":
            _,pieces = dialogue.cc.sections(book,[line.row])
            _,part,parent = pieces[code]
            ensure(parent==point,"wrong_parent")
            if any(c.isalpha() or c.isdigit() for c in "".join(book.verify(part))):
                chosen = part
        for ref in (point,chosen,line.previous,line.following):
            if ref:
                book.verify(ref)
                sources[ref["id"]] = ref
        places[name] = dict(sentence=point["id"],fragment=chosen["id"] if chosen else None)
        origins[name] = line.unit
    note = dict(kind="研究问题",question=raw["问题"],follow_up=raw["待核"],
                statement="机器拟问 · "+raw["问题"]+" 待查 · "+raw["待核"],scope="未决，须回原文核查",
                term="",voice="未明",stance="未明",places=places,groups=origins,
                question_source="machine",protocol=VERSION,edition=book.source["edition"],model=model,
                input=decision["input"],answer=decision["answer"],hold=decision["status"],
                state="machine_candidate",speaker_verified=False,approval="unreviewed",
                publication_eligible=False,retrieval_eligible=False,review_flags=["open_question"],
                evidence=[dict(role="context",ref=r) for r in sources.values()])
    return dict(note,id=digest(note))


def notebook(book, questions, withdrawn=()):
    off = set(withdrawn)
    for q in questions:
        ensure(q["id"]==digest({k:v for k,v in q.items() if k!="id"}) and
               q["protocol"]==VERSION and q["kind"]=="研究问题" and q["edition"]==book.source["edition"]
               and q["state"]=="machine_candidate" and q["approval"]=="unreviewed"
               and q["voice"]=="未明" and q["question_source"]=="machine"
               and not (q["publication_eligible"] or q["retrieval_eligible"] or q["speaker_verified"]),
               "changed_question")
        if q["input"] in off or q["answer"] in off or any(book.source.get(k) in off for k in
                ("work","asset","edition","rev","revision","scope")):
            off.add(q["id"])
        for entry in q["evidence"]:
            ref = entry["ref"]
            ensure(entry["role"]=="context","unverified_support")
            if any(s["page_id"] in off for s in ref["segments"]):
                off.add(ref["id"])
    view = Notebook(questions,{book.source["edition"]:book},withdrawn=off)
    ensure(not view.graph.collection(kind="relation") and not view.graph.collection(kind="reading_lead"),
           "promoted_question")
    return view
