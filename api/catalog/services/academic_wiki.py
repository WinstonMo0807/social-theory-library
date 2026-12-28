"""Regenerate editor-only, evidence-addressable indexes after live access checks."""
from collections import Counter, defaultdict
from uuid import UUID

from .academic_links import ResearchLinks
from .academic_reading import digest, ensure


def page_link(proof):
    page=proof["segments"][0]["page_number"]
    return (f'https://books.winstonmo.com/reader/{UUID(proof["asset"])}'
            f'?page={page}&revision={UUID(proof["rev"])}')


def evidence_index(book, occurrences):
    """One location may belong to different senses. Keep every proposed identity separate."""
    blocks, proofs = {}, {}
    for term,ref in occurrences:
        book.verify(ref)
        rid=ref["id"]
        proofs[rid]=ref
        identity=digest(["mention",rid,term["key"]])
        blocks[identity]=dict(id=identity,kind="mention",state="machine_candidate",
            edition=ref["edition"],term=term["term"],target=term["target"],target_kind=term["kind"],
            term_type=term["role"],term_id=term["key"],refs=[rid],parents=[])
    return list(blocks.values()),proofs


def reading_index(book, blocks, proofs, *, withdrawn=()):
    """Do not place a blocked identity, count or citation in a reader's projection."""
    for key,p in proofs.items():
        ensure(key==p["id"],"rekeyed_proof")
        book.verify(p)
    graph=ResearchLinks(blocks,proofs,withdrawn=withdrawn)
    groups=defaultdict(list)
    for row in graph.collection(kind="mention",edition=book.source["edition"]):
        groups[row["target_kind"],row["target"]].append(row)
    articles=[]
    for (kind,target),rows in sorted(groups.items()):
        blocks=[]
        for row in rows:
            proof=proofs[row["refs"][0]]
            seg=proof["segments"][0]
            blocks.append(dict(id=row["id"],proof=proof["id"],label=row["term"],form=row["term_type"],
                               page=seg["page_number"],start=seg["start"],end=seg["end"],
                               link=page_link(proof)))
        blocks.sort(key=lambda b:(b["page"],b["start"],b["id"]))
        articles.append(dict(kind=kind,target=target,locations=blocks))
    return dict(edition=book.source["edition"],revision=book.source["revision"],snapshot=book.snapshot,
                status="unlinked_mentions",entries=articles)


def verify_withdrawal(book, occurrences):
    blocks,proofs=evidence_index(book,occurrences)
    before=reading_index(book,blocks,proofs)
    if not proofs:
        return before,False
    held=next(iter(proofs))
    after=reading_index(book,blocks,proofs,withdrawn=[held])
    wanted=[dict(entry,locations=[item for item in entry["locations"] if item["proof"]!=held])
            for entry in before["entries"]]
    ensure(after["entries"]==[entry for entry in wanted if entry["locations"]],"nonlocal_invalidation")
    ensure(before==reading_index(book,blocks,proofs),"history_mutated")
    return before,True


def cross_work_links(pages, allowed):
    """Filter both source and target before calculating counts. No inferred citations."""
    active={k:v["work"] for k,v in allowed.items()}
    by_target=defaultdict(list)
    works=set(active.values())
    for page in pages:
        ed=page["edition"]
        if ed not in allowed or page["revision"]!=allowed[ed]["revision"]:
            continue
        for row in page["entries"]:
            if row["kind"]=="work" and row["target"] not in works:
                continue
            by_target[row["kind"],row["target"]].append(dict(
                edition=ed,work=active[ed],blocks=[b["id"] for b in row["locations"]]))
    return [dict(kind=k,target=t,sources=rows,status="unlinked_mentions")
            for (k,t),rows in sorted(by_target.items())]


def chapter_view(book,plan,readings,relations,*,withdrawn=()):
    """A chapter contains candidate statements and open questions, never self-ratifies."""
    ensure(plan["snapshot"]==book.snapshot,"changed_book")
    records,proofs,groups=[],{},defaultdict(list)
    status=Counter()
    for i,part in enumerate(plan["parts"]):
        group=part["group"]
        groups[group].append(i)
        if i not in readings:
            status["pending"]+=1
            continue
        reading=readings[i]
        ensure(reading["proof"]==part["proof"] and reading["group"]==group and
               reading["approval"]=="unreviewed","unbound_reading")
        status[reading["status"]]+=1
        for unit in reading["units"]:
            ensure(unit["state"]=="machine_candidate","unauthorized_state")
            refs=[]
            for item in unit["evidence"]:
                proof=item["ref"]
                book.verify(proof)
                proofs[proof["id"]]=proof
                refs.append(proof["id"])
            records.append(dict(unit,refs=refs,parents=[],group=group,edition=book.source["edition"]))
    for row in relations:
        ensure(row["kind"]=="relation" and row["state"]=="machine_candidate" and
               row["parents"]==[row["subject"],row["target"]],"bad_relation")
    graph=ResearchLinks([*records,*relations],proofs,withdrawn=withdrawn)
    chapters=[]
    by_group=defaultdict(list)
    for row in records:
        if row["id"] in graph.nodes:
            by_group[row["group"]].append(row["id"])
    for group,indices in groups.items():
        chapters.append(dict(group=group,windows=len(indices),processed=sum(i in readings for i in indices),
                             units=by_group[group]))
    return dict(edition=book.source["edition"],snapshot=book.snapshot,chapters=chapters,
                status=dict(status),state="machine_draft",nodes=graph.nodes,
                backlinks=dict(graph.incoming),risks=[k for k,v in graph.nodes.items() if v.get("review_flags")])
