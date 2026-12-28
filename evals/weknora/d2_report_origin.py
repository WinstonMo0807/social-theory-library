"""One frozen passage per edition. Machine extraction is not independent grading."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import sleep

from d2_reported_passages import ROOT, CATALOG, guarded, safe, key, freeze, locked, valid, sha
from d2_continuous import MODEL, Reader
from d2_work import volume, shelf
from d2_discourse_plan import ROOT as READING

QUOTES = "c8a992645aaf8cb8d2816fdd07f0d52d3ebe7f24e6bcf57ad966824c90264f1c"


def run(check,store,seal,batches):
    from catalog.services.retrieval import report_origin as ro
    from catalog.services.academic_links import MentionIndex,vocabulary
    source=locked(ROOT/"passages.json",QUOTES)
    catalog=locked(READING/"chapter-catalog.json",CATALOG)
    items,statuses,current=shelf(check)
    def lexicon():
        valid(MentionIndex(vocabulary({v["work"] for v in items})).fingerprint==source["lexicon"],"lexicon")
    lexicon()
    driver=sha(Path(ro.__file__))
    valid(sha(Path(ro.rp.__file__))==source["code"] and source["atlas"]==CATALOG,"source")
    draft=dict(quotes=QUOTES,protocol=driver,model=MODEL,books={})
    plan=locked(ROOT/"selection.json",seal) if seal else None
    if plan:
        valid(plan["model"]==MODEL and plan["protocol"]==driver and plan["quotes"]==QUOTES,"study")
    stats=Counter()
    receipts={}
    reader=Reader(check,store,batches)
    try:
        for n,item in enumerate(items,1):
            current()
            ed=item["edition"]
            book,parts=volume(item,statuses,store,check,current)
            entry=source["entries"][ed]
            k,s=entry["receipt"]
            data=store.get(k)
            atlas=store.get(catalog["editions"][ed]["atlas"])
            valid(key(data)==s and key(atlas)==data["atlas"] and
                  data["snapshot"]==book.snapshot==entry["snapshot"],"snapshot")
            rows=data["reports"]
            valid(rows,"empty")
            row=min(rows,key=lambda v:ro.priority(book,v))
            valid(len(ro.rp.graph(book,[row]).nodes)==2,"source_graph")
            (_,context),=ro.contexts(book,parts,atlas,[row],check)
            request=ro.request(book,row,context,MODEL)
            handle,prompt,body,shape,limit=request
            choice=[row["id"],key(context),handle]
            draft["books"][ed]=choice
            stats.update(books=1,joined=int(len(row["passage"]["segments"])>1),
                         nested=int("nested" in row["flags"]),before=int(bool(context["before"])),
                         after=int(bool(context["after"])),known=int(any(f["speaker"] for f in row["frames"])))
            if plan:
                valid(choice==plan["books"][ed],"changed_pick")
                reply=reader.ask("reported-origin",handle,prompt,body,shape,current,limit)
                if reply is None:
                    print("pending",n,flush=True)
                    return
                value=ro.bind(book,row,context,MODEL,reply)
                valid(not value["speaker_verified"] and not value["retrieval_eligible"] and
                      not value["publication_eligible"] and value["parent"]==row["id"],"unsafe")
                receipts[ed]=[key(reply),key(value)]
                stats.update(k+"_"+v for k,v in value["status"].items())
                stats[value["agreement"]]+=1
                stats["suggested_"+value["suggested_role"]]+=1
            current()
            if not n%4:
                print("through",n,stats["actor_unique"],flush=True)
                sleep(.3)
    finally:
        reader.finish()
    current()
    lexicon()
    valid(stats["books"]==len(draft["books"])==58,"incomplete")
    if not plan:
        print("selection",freeze(ROOT/"selection.json",draft),dict(stats),flush=True)
        return
    valid(plan==draft and len(receipts)==58,"different_set")
    output=dict(plan=seal,entries=receipts,stats=dict(stats),approved=False)
    print("readings",freeze(ROOT/"readings.json",output),dict(stats),flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--seal")
    parser.add_argument("--batches",type=int,choices=range(16),default=0)
    args=parser.parse_args()
    valid(args.seal or not args.batches,"lock_first")
    safe(lambda:guarded("report-origin",lambda check,store:run(check,store,args.seal,args.batches)))
