"""Build a local reverse lookup from already authorized positions in the 58-volume guide."""
from collections import Counter
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch

from scholar.edition_trial import session, StrictProbe, sha, key, valid


def run(check,store):
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.research import work_mentions as wm
    from catalog.services.retrieval import scholarly_context as ctx
    from d2_scholar_trial import limited
    from d2_work import shelf
    from resource_cycle import app
    valid(app.is_dir(),"missing_desk")
    import book_review_desk as ui

    start=monotonic()
    watch,budget=limited(store,check)
    items,access,current=shelf(watch)
    manifest,guide,index=ui.term_guide()
    targets=wm.vocabulary(index)
    code=wm.code()
    works={i["work"] for i in items}
    valid(len(items)==58 and len(works)==57 and set(targets.values())<=works
          and guide["books"].keys()=={i["edition"] for i in items},"different_shelf")
    records,handles={},{}
    counts=Counter()
    for n,item in enumerate(items,1):
        watch()
        ed=item["edition"]
        link=guide["books"][ed]
        valid((link["stamp"],link["work"],link["asset"],link["revision"])==
              (item["revision"],item["work"],item["asset"],item["rev"]),"different_version")
        part=ui.artifact(link["key"],link["body"])
        book=authorized_volume(item,access,watch)
        ident=[code,wm.VERSION,manifest,index.fingerprint,book.snapshot,link]
        handle=key(ident)
        def prepare():
            return dict(identity=ident,rows=wm.positions(book,part,index,targets,watch))
        result=store.step("work-mentions",handle,prepare,current)
        valid(result["identity"]==ident and part["source"]==book.source and
              part["snapshot"]==book.snapshot and part["protocol"]==ctx.PROTOCOL,"wrong_guide")
        rows=result["rows"]
        # Verify the reverse lookup against the independent original postings, also on resume.
        expected=set()
        for page,_,_,lines in part["pages"]:
            for line in lines:
                for k,a,b in line[3]:
                    if k in targets:
                        if targets[k]==item["work"]:
                            counts["same_work"]+=1
                        else:
                            expected.add((page,a,b,targets[k]))
        valid(len(rows)==len(expected) and expected=={(p,a,b,targets[k]) for p,_,_,_,k,a,b,_,_ in rows},
              "incomplete_positions")
        for p,pid,checksum,bounds,k,a,b,hints,uid in rows:
            watch()
            page=book.pages[p-1]
            valid((pid,checksum)==(page.key,page.checksum) and wm.hints(page.text,a,b)==hints,
                  "wrong_page")
            ref=book.evidence([(p,a,b)])
            raw,=book.verify(ref)
            valid("".join(raw.split())=="".join(index.entries[k]["term"].split())
                  and uid==wm.digest([wm.VERSION,item["work"],ref["id"],targets[k]]),"wrong_binding")
            counts.update(mentions=1,unmarked=int(not hints),multiple=int(len(hints)>1),
                          titles_and_pages=int({"brackets","pages"}<=hints.keys()),
                          titles_and_quotes=int({"brackets","quotes"}<=hints.keys()))
        records[ed]=rows
        counts.update(editions=1,with_mentions=int(bool(rows)))
        handles[ed]=[handle,key(result)]
        del part,book
        if n%4==0 or n==len(items):
            current()
            valid(wm.code()==code,"code_changed")
            budget.measure(n,"works")
            print("checked",n,flush=True)
            sleep(.25)
    data=wm.table(manifest,guide,index,records,watch)
    allowed={i["edition"]:i for i in items}
    for mode in wm.MODES:
        result=list(wm.select(data,manifest,index,allowed,mode,"",False,watch))
        tag=mode.removeprefix("work_") if mode!="work_mentions" else "total"
        valid(len(result)==len({r[-1]["id"] for r in result})==data["counts"].get(tag,0),"lost_links")
    current()
    valid(ui.term_guide()[2].fingerprint==index.fingerprint and wm.code()==code,"changed_material")
    stamp=wm.digest(data)
    store.put(stamp,data)
    valid(ui.artifact(stamp)==data,"lost_index")
    proof=dict(table=stamp,compiled=handles,counts=dict(counts),code=sha(Path(__file__)),
               navigation_only=True,verified_citations=None,publication=False,model_calls=0)
    receipt=key(proof)
    store.put(receipt,proof)
    valid(store.get(receipt)==proof,"lost_proof")
    print("table",stamp,"receipt",receipt,dict(counts),data["counts"],
          "seconds",round(monotonic()-start,2),flush=True)


if __name__=="__main__":
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("work-mentions",False,run))
