"""Private same-chapter comparison. Reuse the exact vectors imported into Standard, one page at a time."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic, sleep

import d2_bound_packets as bp
from d2_chapter_threads import RECEIPTS, guarded, safe, BASE, desk, key, fetch, valid, sha, reopen

OUT = "chapter-passages.status.jsonl"


def audit(check,store,options):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services import discovery_projection as dp
    from catalog.services.retrieval import chapter_passages as cp, chapter_threads as ct
    from catalog.services.retrieval.academic_exact import live_scope
    from catalog.services.retrieval.compiled_evidence import identity
    from resource_cycle import host
    import chapter_thread_desk as ui

    began = monotonic()
    counters, totals = Counter(), Counter()
    start = host.sample({})
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0]=="on","writeable")
    head,inputs=ui.current()
    valid(inputs and head["checkpoint"]==options.threads,"chapter_receipt_changed")
    prior=desk.last(BASE/OUT)
    receipt,live,lex=inputs
    docs,items,statuses,scope=bp.inputs(check,store)
    index=dp.verify_generation_index(g)
    admin=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    reader=get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    manifest=ui.read("discourse-1/chapter-catalog.json",ui.MANIFEST)["editions"]
    access,books=ui.allowed(admin,manifest,[])
    def code():
        return [sha(Path(m)) for m in (cp.__file__,cp.look.literal.terms.__code__.co_filename,
                                      bp.__file__,bp.plans.__file__,__file__)]
    source=dict(version=cp.VERSION,code=code(),threads=options.threads,lexicon=lex.fingerprint,
                generation=str(g.pk),model=g.config_snapshot["embedding_artifact"],
                edition_plan=bp.MANIFEST,index=key(index))
    def stable():
        scope()
        valid(desk.last(BASE/RECEIPTS)==head and desk.last(BASE/OUT)==prior,"changed_input")
    stable()
    valid(len(books)==len(items)==58 and books.keys()==receipt["books"].keys() and
          dp.verify_generation_index(g)==index,"changed_shelf")
    by_book={}
    for ordinal,it in enumerate(items,1):
        check()
        ed=it["edition"]
        entry=ui.artifact(*receipt["books"][ed])
        groups={k:m for k,m in entry["groups"].items() if m["counts"]["sections"]>1}
        counters.update(editions=1,chapters=len(entry["groups"]),examined=len(groups))
        if not groups:
            continue
        def fresh():
            stable()
            reader.refresh_from_db(fields=["is_active","is_staff"])
            who,allowed,current=live_scope(reader,[ed])
            valid(who and not reader.is_staff and allowed==statuses and current==[books[ed]]
                  and ui.allowed(ui.current_operator(admin),manifest,[ed])==(access,books)
                  and all(it[k]==v for k,v in books[ed].items()),"changed_access")
        fresh()
        book=ui.authorized_volume(it,access,check)
        idx=live[3]["index"][ed]
        queue=fetch(store,idx["queue"])
        atlas=fetch(store,queue["atlas"])
        ledger=fetch(store,live[4]["books"][ed])
        records=[]
        if ed in live[2]["books"]:
            records,_=ui.ui.rebuild(book,manifest[ed],live,check)
        plan=book.plan(check,780)
        pointer=docs["books"][ed]
        bundle=store.get(pointer["key"])
        valid(identity(bundle)==pointer["body"] and bundle["source_complete"] and
              bp.plans.snapshot(g,it)==bundle["info"] and
              entry["snapshot"]==book.snapshot==atlas["snapshot"],"changed_snapshot")
        rows=[r for batch in bundle["groups"] for r in batch["rows"]]
        valid(len(rows)==it["kw"]==len({r[0] for r in rows}),"missing_windows")
        by_book[ed]={}
        for root,expected in groups.items():
            fresh()
            t=ct.assemble(book,plan,atlas,queue,ledger,int(root),records,ui.artifact,lex,check)
            valid(t and dict(group=t.group["id"],seal=t.seal,counts=t.counts)==expected,"chapter_changed")
            windows=cp.intervals(book,t,atlas,rows)
            selected=[v["window"] for v in windows.values()]
            def generate():
                features={}
                for pos in range(0,len(selected),bp.WIDTH):
                    fresh()
                    part=selected[pos:pos+bp.WIDTH]
                    valid(bp.plans.rows(g,it,book,bundle["info"],check,part)==part,"changed_anchor")
                    vectors=bp.vectors(g,it,part)
                    fresh()
                    features.update((w[0],v) for w,v in zip(part,vectors,strict=True))
                    counters.update(vector_batches=1,read_vectors=len(part))
                    sleep(.1)
                return cp.propose(book,t,windows,features,source["model"],lex,check)
            handle=key(["revisit",source,t.seal,pointer["body"]])
            missing=store.get(handle) is None
            if missing and counters["new"]>=4*options.batches:
                print("deferred",dict(counters),flush=True)
                return
            report=store.step("chapter-passages",handle,generate,fresh)
            valid(report["model"]==source["model"] and report["windows"]==sorted(selected,key=lambda w:(w[1:4],w[0])),
                  "stale_windows")
            graph,proofs=cp.replay(book,t,atlas,report,lex,check)
            links=graph.collection(kind="passage_revisit")
            valid(len(links)==report["counts"]["candidates"] and graph.collection(kind="chapter_revisit")==t.links()
                  and all(not (v["speaker_verified"] or v["publication_eligible"] or v["retrieval_eligible"])
                          for v in links),"lost_path")
            opened={s for v in links for s in v["refs"]}
            for uid in sorted(opened):
                reopen(book,proofs[uid],reader,check)
                counters.update(reopened=1,cross=int(len(proofs[uid]["segments"])>1))
            if links:
                off=links[0]["target"]
                cut,_=cp.replay(book,t,atlas,report,lex,check,withdrawn=[off])
                valid(cut.nodes.keys()==graph.nodes.keys()-graph.affected([off]) and
                      links[0]["id"] not in cut.nodes,"withdrawal")
                counters.update(withdrawals=1)
            valid(cp.replay(book,t,atlas,report,lex,check)[0].nodes==graph.nodes,"restore")
            fresh()
            valid(bp.plans.snapshot(g,it)==bundle["info"] and store.get(handle)==report,"changed_under_read")
            counters.update(new=int(missing),reused=int(not missing),from_notes=sum(bool(v["proposal"]) for v in links),
                            alerts=sum(any(t.rows[j]["alert"] for j in v["lines"]) for v in links),
                            source_only=sum(not any(p["source_index"]==i for p in t.links())
                                            for i in {v["source_index"] for v in links}))
            by_book[ed][root]=[handle,key(report)]
            totals.update(report["counts"])
            print("edition",ordinal,"root",root,report["counts"],flush=True)
    stable()
    valid(counters["examined"]==receipt["checks"]["multi"] and totals["lines"]==receipt["checks"]["multi_lines"]
          and totals["control"]==receipt["counts"]["paths"] and code()==source["code"] and
          ui.current()[0]==head and ui.current()[1] and ui.allowed(ui.current_operator(admin),manifest,[])==(access,books),
          "incomplete")
    result=dict(inputs=source,books=by_book,counts=dict(totals),state="private_preview")
    stamp=key(result)
    store.put(stamp,result)
    stable()
    valid(fetch(store,stamp)==result,"receipt")
    end=host.sample(start)
    stats=dict(seconds=round(monotonic()-began,3),**{k:[start.get(k),end.get(k)] for k in ("memory","pressure","swap")})
    store.event("chapter-passages",stamp,"verified",counters=dict(counters),host=stats)
    if prior.get("checkpoint")!=stamp:
        desk.append(BASE,OUT,dict(state=result["state"],checkpoint=stamp,threads=options.threads))
    print(stamp,dict(totals),dict(counters),stats,flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("threads")
    cli.add_argument("--batches",type=int,choices=range(16),default=0,help="at most four new chapters each")
    options=cli.parse_args()
    safe(lambda:guarded("chapter-passages",lambda check,store:audit(check,store,options)))
