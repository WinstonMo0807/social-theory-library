"""Opened-question audit of two extents. Never retrospectively change the direct proof."""
from collections import Counter
from pathlib import Path
from d2_terms_follow import FOLDER, SCORES, READINGS, locked, guarded, safe, shelf, key, valid, freeze
from d2_unseen import sha
from d2_unseen_score import contains


def audit(check,store):
    from catalog.services.retrieval import reading_extent, term_navigation as nav
    from catalog.services.academic_reading import authorized_volume
    from catalog.models import RevisionPage
    import context_desk as ctx
    follow="0360b9edd04d8dcc90de839da65ec1158e0f8ca6c8b3a248628a1fef48437f1c"
    previous=locked(FOLDER/"follow.json",follow)
    valid(previous["scores"]==SCORES and previous["reading"]==READINGS,"previous")
    scores=locked(FOLDER/"scores.json",SCORES)
    seal=locked(FOLDER/"seal-v2.json",scores["seal"])
    origins=locked(FOLDER/"origins.json",locked(FOLDER/"plan.json",seal["plan"])["answers"])
    queries=locked(FOLDER/"queries.json",seal["questions"])
    pairs=locked(FOLDER/"pairs.json",seal["pairs"])
    results=locked(FOLDER/"results.json",scores["results"])
    items,access,current=shelf(check)
    allowed={v["edition"]:v for v in items}
    readings=ctx.artifact(READINGS)
    stats=Counter()
    for uid,source in origins.items():
        current()
        qid=pairs[uid]["explicit"]
        handle,stamp=results["entries"][qid]
        r=store.get(handle)
        valid(key(r)==stamp and r["query"]==qid,"query")
        item=allowed[source["line"]["edition"]]
        book=authorized_volume(item,access,check,raw_only=True)
        for ref in source.values():
            book.verify(ref)
        p=readings["books"][item["edition"]]
        rows=ctx.artifact(p["key"],p["body"])["rows"]
        doc=r["extra"]["direct"][0]
        loc=r["refs"][doc]
        valid(contains(loc,source["passage"]),"mismatch")
        row,=[b for b in rows if b["origin"]==r["extra"]["proofs"][doc]]
        seg=source["line"]["segments"][0]
        exact=row["origin"]==source["passage"]["id"]
        stats["original_proof" if exact else "other_proof"]+=1
        page=RevisionPage.objects.get(document_revision_id=item["rev"],pk=seg["page_id"])
        word=book.verify(book.evidence(row["roles"]["term"][1]))[0]
        valid(word in nav.quoted_terms(queries[qid]) and
              contains(loc,book.evidence(row["roles"]["naming"][1])),"wrong proof")
        extend=reading_extent.extension(page,item["rev"],row)
        proof,coords=row["roles"]["context"]
        ref=book.evidence(coords)
        valid(proof==ref["id"] and book.verify(ref),"reading")
        def covers(v):
            return contains(dict(v,revision=v["rev"]),source["line"])
        before=covers(ref)
        after=before
        if extend:
            more=book.evidence(extend[1])
            valid(more["id"]==extend[0] and book.verify(more),"extra")
            after=after or covers(more)
        for name,value in dict(document=contains(loc,source["line"]),context=before,
                               context_or_extension=after,offered=bool(extend)).items():
            stats[name]+=value
            if exact:
                stats["original_"+name]+=value
    current()
    valid(stats["original_proof"]==previous["stats"]["bound"] and
          stats["original_context"]==previous["stats"]["reading_whole"],"previous result")
    print("extent",freeze(FOLDER/"extent.json",dict(follow=follow,code=sha(Path(reading_extent.__file__)),
          stats=stats,human=None)),dict(stats))


if __name__=="__main__":
    safe(lambda:guarded("term-extent",audit))
