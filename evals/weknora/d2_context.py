"""Rebuild only changed context guides from frozen, authorized reading inputs."""
from collections import Counter
from hashlib import sha256
import argparse
import json
import os
from pathlib import Path
import time

from d2_verify import SNAPSHOTS
from d2_work import BASE, desk, shelf, volume, TrialGuard
from deep_read import SHA


def build(check, selected):
    items, access, scope = shelf(check)
    from theory_jobs import Archive
    from catalog.services.academic_links import MentionIndex, vocabulary
    from catalog.services.academic_reading import digest, ensure
    from catalog.services.retrieval import scholarly_context as ctx
    from catalog.services.retrieval.compiled_evidence import identity
    works = {item["work"] for item in items}
    index = MentionIndex(vocabulary(works))
    code = sha256(Path(ctx.__file__).read_bytes()).hexdigest()
    output = {}
    total = Counter()
    start = time.monotonic()
    with Archive(BASE/"artifacts") as archive:
        seed = archive.get(SNAPSHOTS["mentions"])
        ensure(digest(seed)==SNAPSHOTS["mentions"] and seed["scope"]==SHA and
               seed["lexicon"]==index.fingerprint and len(seed["keys"])==len(items), "changed_inputs")
        for slot,n in enumerate(selected):
            if slot and slot%4==0:
                scope()
                ensure(MentionIndex(vocabulary(works)).fingerprint==index.fingerprint,"lexicon_drift")
                time.sleep(.5)
            item = items[n-1]
            book, _ = volume(item, access, archive, check, scope)
            pointer = seed["keys"][n-1]
            ensure(pointer==digest([book.snapshot,index.fingerprint]), "postings_id")
            postings = archive.get(pointer)
            ensure(postings and postings["edition"]==item["edition"], "wrong_book")
            key = digest([ctx.PROTOCOL,code,identity(postings)])
            def work():
                return ctx.compile_guide(book,index,postings,check)
            guide = archive.step("reading-context",key,work,scope)
            ensure(guide["source"]==book.source and guide["snapshot"]==book.snapshot and
                   guide["protocol"]==ctx.PROTOCOL and guide["lexicon"]==index.fingerprint, "stale_context")
            checked = 0
            found = Counter()
            last = (0,0)
            for page,uid,checksum,row in ctx.browse(guide["pages"],"any",None,check):
                original = book.pages[page-1]
                ensure((uid,checksum)==(original.key,original.checksum) and last<=(page,row[0]), "wrong_page")
                ctx.verify_row(original.text,row,index.entries)
                last=(page,row[1])
                found.update((k,page,a,b) for k,a,b in row[3])
                checked += 1
            expected = Counter((k,*location) for k,locations in postings["hits"].items() for location in locations)
            ensure(found==expected and checked==guide["counts"]["rows"], "missing_mention")
            scope()
            output[item["edition"]]=dict(key=key,body=identity(guide),stamp=item["revision"],
                                          revision=item["rev"],work=item["work"],asset=item["asset"])
            total.update(guide["counts"])
            if slot%4==3 or slot+1==len(selected):
                print(json.dumps(dict(books=slot+1,pages=total["pages"],forms=total["mentions"],
                                      seconds=round(time.monotonic()-start,2))),flush=True)
        ensure(MentionIndex(vocabulary(works)).fingerprint==index.fingerprint,"lexicon_drift")
        scope()
        if len(output)==58:
            ensure(total["mentions"]==30719 and total["pages"]==23462,"shelf_counts")
        manifest=dict(scope=SHA,protocol=ctx.PROTOCOL,code=code,lexicon=index.fingerprint,books=output,
                      counts=dict(total),stage="navigation_only",complete=len(output)==len(items))
        key=digest(manifest)
        archive.put(key,manifest)
    return dict(manifest=key,counts=total,books=len(output),seconds=round(time.monotonic()-start,2))


if __name__=="__main__":
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument("--edition",type=int,choices=range(1,59),metavar="1..58",nargs="+")
    args=parser.parse_args()
    selected=args.edition or list(range(1,59))
    if len(set(selected))!=len(selected):
        parser.error("duplicate edition")
    desk.verify_directory(BASE)
    try:
        with TrialGuard(BASE,"context-guide") as monitor:
            def check():
                monitor.check()
                if desk.request(BASE)!="release":
                    raise InterruptedError("operator")
            print(json.dumps(build(check,selected)))
    except InterruptedError:
        raise SystemExit(42)
