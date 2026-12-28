"""Read back every uncovered interval of all impacted Wiki notes, no draft writes."""
from collections import Counter
from pathlib import Path
from d2_report_backlinks import ROOT,QUOTES,SOURCE
from d2_report_origin import locked, guarded, safe, key, sha, freeze, valid
from d2_edition_proofs import load
from d2_work import SHA, shelf, desk

EDGES = "596dd790ee6842391ffb99fef3b01d8e58d8dd62748edbb678491e4569646575"


def check_margins(check, store):
    import context_desk as ctx
    from catalog.services.retrieval import report_margin as margin, page_witness as witness, edition_proofs as ep
    from catalog.services.academic_links import MentionIndex,vocabulary
    from catalog.services.academic_reading import authorized_volume, Volume
    from catalog.services.retrieval.locators import current_source_locators
    from django.contrib.auth import get_user_model
    from reading.academic_reference import research_reference
    from reading import research
    from django.db import connection

    desk.verify_directory(ROOT)
    with connection.cursor() as c:
        c.execute("SHOW transaction_read_only")
        valid(c.fetchone()[0]=="on","readonly")
    previous=locked(ROOT/"backlinks.json",EDGES)
    docs=ctx.artifact(SOURCE)
    terms=ctx.artifact(docs["wording"])
    index=locked(ROOT/"passages.json",QUOTES)
    valid(previous["scope"]==docs["scope"]==terms["scope"]==SHA and previous["quotes"]==QUOTES
          and previous["wiki"]==SOURCE and previous["code"][:-1]==[sha(Path(m.__file__)) for m in
              (ep,ep.wording,ep.wording.speech,ep.wording.context_names,witness,margin.bridge)] and
          index["code"]==sha(Path(margin.bridge.reports.__file__)),"scope")
    items,statuses,current=shelf(check)
    user=get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    def authorize():
        current()
        user.refresh_from_db()
        valid(user.is_active and not user.is_staff and
              MentionIndex(vocabulary({v["work"] for v in items})).fingerprint==index["lexicon"],"access")
    seen, missed, events, outcomes = set(), set(), set(), {}
    stats=Counter()
    for n,item in enumerate(items,1):
        ed=item["edition"]
        saved=previous["books"][ed]
        if not saved["edges"]:
            continue
        authorize()
        book=authorized_volume(item,statuses,check)
        k,s=index["entries"][ed]["receipt"]
        data=store.get(k)
        bundle=load(docs["books"][ed],ctx)
        wording=load(terms["books"][ed],ctx)["rows"]
        valid(key(data)==s and data["snapshot"]==book.snapshot==saved["snapshot"]
              and all(book.source[k]==v for k,v in bundle["source"].items()), "snapshot")
        raw=Volume(bundle["source"],book.pages,[])
        keys=sorted(bundle["anchors"])
        locs={}
        for j in range(0,len(keys),64):
            check()
            locs.update(current_source_locators([dict(anchor_id=k) for k in keys[j:j+64]],[item["access"]]))
        valid(locs.keys()==bundle["anchors"].keys(),"inactive_anchor")
        def render(off):
            return witness.PageProjection(bundle,wording,raw,locs,check,withdrawn=off)
        records=data["reports"]
        graph=margin.bridge.review_graph(book,render,records,check,current)
        valid(graph.collection(kind="quotation_review")==saved["edges"],"changed_graph")
        projection=render([])
        def project(*off):
            return margin.supplement(book,graph,projection,records,withdrawn=off)
        extended=project()
        rows=extended.collection(kind="context_supplement")
        valid(len(rows)==sum(not e["complete_context"] for e in saved["edges"]),"missed")
        stats.update(editions=1,pairs=len(saved["edges"]),incomplete=len(rows))
        by_block={key([margin.bridge.reports.VERSION,r["id"],"wiki"]):r for r in records}
        for row in rows:
            pair=graph.nodes[row["parents"][0]]
            old,quoted=pair["parents"]
            record=by_block[quoted]
            draft=projection.draft(old)
            role=draft["sources"][draft["focus"]]["roles"]
            quote=record["passage"]
            seen.add(quote["id"])
            missing=[p["ref"] for p in row["missing"]]
            missed.update(r["id"] for r in missing)
            stats.update("side_"+p["side"] for p in row["missing"])
            stats.update(parts=len(missing),omitted=row["omitted"],
                         straight=int("check_straight_pair" in row["flags"]),issues=len(row["extra"]))
            events.update(v["trigger"]["id"] for v in row["extra"])
            # Verify the complement independently of the interval algorithm, one page at a time.
            for seg in quote["segments"]:
                npage,a,b=seg["page_number"],seg["start"],seg["end"]
                marks=bytearray(b-a)
                for p,x,y in role["context"]["spans"]:
                    if p==npage:
                        for t in range(max(x,a),min(y,b)):
                            marks[t-a]+=1
                for r in missing:
                    part,=r["segments"]
                    if part["page_number"]==npage:
                        valid(a<=part["start"]<part["end"]<=b,"overreach")
                        for t in range(part["start"],part["end"]):
                            marks[t-a]+=1
                valid(all(v==1 for v in marks),"gap_or_repeat")
            for proof in [margin.source(book,role["context"]),quote,*missing]:
                check()
                result=research_reference(user,book,proof)
                fresh=research.resolve_reference(result["reference"],research.citation_reader(user),strict=True)
                valid(fresh["quote"]=="\n".join(book.verify(proof)) and fresh["source_status"]=="available",
                      "different_words")
                stats["reopened"]+=1
            for uid in dict.fromkeys([old,quoted,row["id"],*row["refs"]]):
                check()
                removed=project(uid)
                valid(row["id"] not in removed.nodes and
                      set(removed.nodes)==set(extended.nodes)-extended.affected([uid]),"withdrawal")
                stats["withdrawals"]+=1
            print("margin",n,pair["focus"],row["omitted"],row["length"],
                  dict(Counter(v["kind"] for v in row["extra"])),len(missing),flush=True)
        valid(project().nodes==extended.nodes,"restore")
        outcomes[ed]=key(rows)
        authorize()
    authorize()
    stats.update(quotes=len(seen),unique_parts=len(missed),unique_signals=len(events))
    valid(stats["pairs"]==previous["stats"]["matches"] and
          stats["incomplete"]==previous["stats"]["incomplete"],"coverage")
    receipt=dict(prior=EDGES, code=sha(Path(margin.__file__)), books=outcomes, stats=dict(stats), state="review_only")
    print("result",freeze(ROOT/"margins.json",receipt),dict(stats),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("quote-context",check_margins))
