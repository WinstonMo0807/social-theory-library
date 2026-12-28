"""Audit the original files behind gaps in the 58-edition full-text survey, one at a time."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import resource
import time
from unittest.mock import patch

from books import physical_refresh as lineage, verify_physical as physical
from books.verify_annotated_queue import Foreground
from contexts import session, preflight
from contexts.batch_guard import BatchGuard
from d2_discourse_plan import BASE,desk,sha,key,valid
from d2_ordered_wiki import sources
from resource_cycle import inactive


def run(check,store,args):
    import fitz
    import ordered_desk as ui
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.research import unindexed_pages as audit
    from catalog.services.research import book_compilation as bc

    start=time.monotonic()
    def programs():
        return [sha(Path(p)) for p in (__file__,lineage.__file__,physical.__file__,audit.__file__)]
    code=programs()
    valid(1<=args.limit<=58 and inactive(),"bad_scope")
    items,statuses,_,_,preview,events,off,fresh=sources(check)
    head,receipt=ui.compilation(ui.latest())
    valid(head["checkpoint"]==args.after and receipt["origin"]["preview"]==preview
          and key(events)==receipt["origin"]["edits"],"different_source")
    def current():
        fresh()
        valid(head==desk.last(BASE/bc.STATUS) and inactive() and code==programs(),"stale")
    current()
    totals,receipts=Counter(),[]
    new=0
    for n,item in enumerate(items[:args.limit],1):
        check()
        book=authorized_volume(item,statuses,check,raw_only=True)
        todo=list(audit.gaps(book))
        valid(not off.intersection(p["id"] for p in todo),"withdrawn")
        binding=dict(protocol="unindexed-1",program=code,snapshot=book.snapshot,
                     book=n,pages=len(book.pages),gaps=todo,renderer=fitz.VersionBind)
        if todo:
            current()
            reader,original,signature,depth=lineage.lineage(item,off,check)
            valid(reader.sha256==original.sha256==book.source["asset_hash"] and
                  reader.page_count==original.page_count==len(book.pages),"different_edition")
            binding.update(files=[str(reader.pk),str(original.pk),signature],depth=depth)
        slot=key(binding)
        saved=store.get(slot)
        if saved is None:
            rows=[]
            if todo:
                # Verify both physical files before comparing pages. Never re-OCR a volume.
                root,root_stat=physical.verified(original,book,check)
                copy,copy_stat=physical.verified(reader,book,check)
                with fitz.open(str(root)) as doc:
                    valid(doc.is_pdf and not doc.needs_pass and len(doc)==len(book.pages),"wrong_pdf")
                    for i,expected in enumerate(todo):
                        check()
                        if i%4==0:
                            current()
                        rows.append(audit.inspect(book,expected,doc[expected["number"]-1],check))
                valid(root.stat()==root_stat and copy.stat()==copy_stat,"file_changed")
            current()
            saved=dict(binding=binding,results=rows)
            store.put(slot,saved)
            new+=1
        valid(saved["binding"]==binding and store.get(slot)==saved
              and len(saved["results"])==len(todo),"stale_record")
        for p,row in zip(todo,saved["results"],strict=True):
            valid(p.items()<=row.items() and not row["human_checked"] and not row["eligible_as_text"],
                  "wrong_page")
            totals[row["kind"]]+=1
            totals.update(interior=int(bool(row["left"] and row["right"])),
                          annotations=int(row["annotations"] or row["widgets"]),
                          cropped=int(row["cropped"]),with_letters=int(row["letters"]>0),
                          with_digits=int(row["digits"]>0))
        totals.update(editions=1,with_gaps=int(bool(todo)),pages=len(book.pages),gaps=len(todo))
        receipts.append([slot,key(saved)])
        if n%4==0 or n==args.limit:
            current()
            print("editions",n,"gaps",totals["gaps"],"new",new,flush=True)
            if n<args.limit:
                time.sleep(1)
    current()
    valid(len(receipts)==args.limit and (args.limit<58 or
          (totals["pages"]==23462 and totals["gaps"]==216)),"different_survey")
    summary=dict(source=args.after,code=code,receipts=receipts,counts=dict(totals),models=0,
                 ocr=0,images_saved=0,publication=False,human_review=None)
    stamp=key(summary)
    store.put(stamp,summary)
    current()
    valid(store.get(stamp)==summary,"lost")
    print("verified",stamp,"new",new,dict(totals),round(time.monotonic()-start,2),
          resource.getrusage(resource.RUSAGE_SELF).ru_maxrss//2**20,flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("after")
    cli.add_argument("--limit",type=int,required=True)
    args=cli.parse_args()
    preflight.main(False)
    with patch.object(session,"Probe",Foreground),patch.object(session,"TrialGuard",BatchGuard):
        session.safe(lambda:session.protected("unindexed-pages",False,lambda check,store:run(check,store,args)))
