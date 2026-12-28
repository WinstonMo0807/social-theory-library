"""Bind existing chapter controls to current original-file measurements, without copying text."""
from collections import Counter
from pathlib import Path
import time
from unittest.mock import patch

from books import verify_physical, physical_refresh
from books.verify_annotated_queue import Foreground
from contexts import session,preflight
from contexts.batch_guard import BatchGuard
from d2_discourse_plan import key,sha,valid
from d2_ordered_wiki import sources
from resource_cycle import inactive

REPORT="8fd5d829e7ef72f985a1a0bf2c0a4bd3ae35cabc0b3132889fd3f3ab9708f707"


def run(check,store):
    import fitz
    import chapter_catalog as catalog
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.research import unindexed_pages as pages

    items,statuses,_,_,_,_,off,fresh=sources(check)
    manifest=catalog.read("discourse-1/chapter-gaps.json",catalog.GAPS)
    older={ed:(k,s) for ed,k,s in manifest["entries"]}
    source=catalog.artifact(REPORT)
    totals=Counter()
    mapping={}
    patterns=Counter()
    valid(len(older)==len(manifest["entries"])==30 and len(items)==58 and inactive(),"wrong_shelf")
    for n,(item,receipt) in enumerate(zip(items,source["receipts"],strict=True),1):
        check()
        now=catalog.artifact(*receipt)
        meta=now["binding"]
        ed=item["edition"]
        raw=authorized_volume(item,statuses,check,raw_only=True)
        rows=now["results"]
        valid(n==meta["book"] and meta["renderer"]==fitz.VersionBind
              and raw.snapshot==meta["snapshot"] and meta["gaps"]==list(pages.gaps(raw))
              and bool(rows)==(ed in older) and len(rows)==len(meta["gaps"]),"stale_measurement")
        if not rows:
            continue
        fresh()
        prior=catalog.artifact(*older[ed])
        book=authorized_volume(item,statuses,check)
        reader,origin,signature,depth=physical_refresh.lineage(item,off,check)
        valid([str(reader.pk),str(origin.pk),signature]==meta["files"] and
              book.snapshot==prior["snapshot"] and raw.pages==book.pages and
              origin.sha256==prior["asset"]==book.source["asset_hash"],"stale_origin")
        old=[p for p in prior["rows"] if not p["control"]]
        snippets={}
        targets=[p for p in old if p["glyphs"]]
        if targets:
            # Equality only. Compare inside this edition for display. Do not save text or its digest.
            path,st=verify_physical.verified(origin,book,check)
            with fitz.open(str(path)) as doc:
                valid(doc.is_pdf and not doc.needs_pass and len(doc)==len(book.pages),"wrong_file")
                for sample in targets:
                    check()
                    i=sample["n"]
                    value="".join(doc[i-1].get_text("text").split())
                    valid(value and len(value)==sample["glyphs"],"changed_text")
                    snippets[i]=value
                    patterns[value]+=1
            valid(path.stat()==st,"changed_file")
        sheet=[]
        for a,b,c in zip(old,rows,meta["gaps"],strict=True):
            valid(c.items()<=b.items() and b["id"] not in off and a["n"]==b["number"] and
                  a["page"]==b["id"] and a["page_hash"]==b["checksum"] and
                  bool(a["glyphs"])==(b["kind"]=="pdf_text") and
                  not b["human_checked"] and not b["eligible_as_text"],"different_physical_page")
            i=b["number"]
            same=sorted(j for j,t in snippets.items() if j!=i and t==snippets.get(i))
            interior=bool(b["left"] and b["right"])
            totals.update(pages=1,inside=int(interior),interior_dark=int(interior and a["inside"]>=500),
                          dark=int(a["inside"]>=500),no_dark=int(a["dark"]==0),
                          lighter=int(a["dark"]==0 and b["kind"]=="variable"),same_edition=int(bool(same)),
                          interior_text=int(interior and bool(a["glyphs"])),
                          separated=int(bool(b["left"]) and i==b["left"]+1 and interior))
            sheet.append(dict(n=i,page=b["id"],kind=b["kind"],left=b["left"],right=b["right"],
                              run=b["run"],same=same))
        result=dict(snapshot=book.snapshot,asset=prior["asset"],previous=older[ed][1],
                    observation=receipt[1],pages=sheet,human_review=None)
        fresh()
        mapping[ed]=key(result)
        store.put(mapping[ed],result)
        if n%4==0:
            time.sleep(.5)
    fresh()
    valid(inactive() and mapping.keys()==older.keys() and totals["pages"]==216,"incomplete")
    summary=dict(protocol="original-gap-links-1",prior=catalog.GAPS,original=REPORT,editions=mapping,
                 counts=dict(totals),length_occurrences=sorted([len(s),n] for s,n in patterns.items()),
                 code=sha(Path(__file__)),review=None)
    store.put(key(summary),summary)
    valid(catalog.artifact(key(summary))==summary,"missing_summary")
    print("bound",key(summary),dict(totals),summary["length_occurrences"],flush=True)


if __name__=="__main__":
    preflight.main(False)
    with patch.object(session,"Probe",Foreground),patch.object(session,"TrialGuard",BatchGuard):
        session.safe(lambda:session.protected("gap-binding",False,run))
