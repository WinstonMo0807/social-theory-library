"""Seal a private replay manifest. No approval, persisted plaintext copy or reader ranking."""
from collections import Counter

from d2_chapter_notes import initial, notes, source, Reader, MODEL, guarded, safe, key, valid
from d2_chapter_pass import ATLAS, ROOT, PLAN, locked
from d2_unseen import freeze

REPLIES = "92e918afb6e509bf69f82c674389ce08f0b3a581edc06b902d223db43dda9cbf"


def run(check,store):
    from catalog.services.retrieval import chapter_graph as cg
    from catalog.services.academic_links import ResearchLinks
    data = source(check,store)
    current, book, plan, row, atlas, left, right = data
    labels, responses = initial(check,store,data)
    drafts = notes(Reader(check,store,0),data,labels,responses)
    for i,d in drafts.items():
        handle = cg.clause_review.request(book,plan,row,i,MODEL,store.get(d["input"]))[0]
        responses.append([handle,key(store.get(handle))])
    valid(key(responses)==REPLIES and len(dict(responses))==25, "changed answers")
    expected = dict(responses)
    def fetch(k):
        value = store.get(k)
        valid(k in expected and expected[k]==key(value), "unsealed")
        return value
    replay = cg.reread(book,plan,row,left,MODEL,fetch,check)
    valid(replay==(labels,drafts),"replay_changed")
    reviews = cg.assessments(book,plan,row,MODEL,labels,drafts,fetch,check)
    graph, proofs = cg.build(book,plan,atlas,left,right,labels,drafts,reviews=reviews)
    summary, = graph.collection(kind="chapter_review")
    stats = Counter()
    for k,p in proofs.items():
        book.verify(p)
        valid(k==p["id"], "changed evidence")
    for i,k in enumerate([*proofs,*graph.nodes]):
        if not i%12:
            current()
        affected = graph.affected([k])
        next_graph = ResearchLinks(graph.nodes.values(),proofs,withdrawn=[k])
        valid(affected and summary["id"] in affected and
              graph.nodes.keys()-affected==next_graph.nodes.keys() and
              not next_graph.backlinks(k), "stale graph")
        stats["withdrawals"]+=1
    restored, again = cg.build(book,plan,atlas,left,right,labels,drafts,reviews=reviews)
    valid(again==proofs and restored.nodes==graph.nodes,"changed history")
    stats.update(Counter(r["kind"] for r in graph.nodes.values()))
    stats.update(proofs=len(proofs), conflicts=sum(r["conflict"] for rows in labels.values() for r in rows),
                 checks=len(reviews), secondary_hits=sum(bool(v.get("selected")) for v in reviews.values()),
                 unreconciled=sum("unit" not in d for d in drafts.values()),
                 pending=sum(len(d.get("followup",[])) for d in drafts.values()),
                 approved=0, held=len(drafts))
    output = dict(source=book.source, snapshot=book.snapshot, atlas=key(atlas), map=ATLAS,
                  plan=locked(ROOT/"plan.json",PLAN)["rows"][34], group=left["group"], model=MODEL,
                  responses=responses, graph=key(graph.nodes), stats=dict(stats), status="review_only")
    current()
    print("sealed",freeze(ROOT/"chapter-review.json",output),dict(stats),flush=True)


if __name__ == "__main__":
    safe(lambda:guarded("chapter-graph",run))
