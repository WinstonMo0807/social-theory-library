"""Second, source-only pass. Reuse completed intervals and split a failed long model request."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from d2_continuous import FOLDER, selections, sha, valid, locked, key, guarded, safe, freeze, MODEL, Reader

SEAL = "6bd08f4fa8730e3e8d32a9fdaffa5a5058d85e7b044306c3d97b24f1e90dab7f"


def relabel(book, rows, groups, cr, replies, get):
    labels = {}
    handles = []
    for a,b in groups:
        handle = cr.request(book,rows,a,b,MODEL)[0]
        raw = get(handle)
        valid(raw is not None and replies[handle] == key(raw), "role_response")
        handles.append(handle)
        labels.update(cr.bind(book,rows,a,b,MODEL,raw))
    valid(list(labels) == [v.proof["id"] for v in rows], "missing_role")
    return labels, handles


def annotate(reader, cn, book, run, rows, labels, start, end, current, job="continuous-notes"):
    handle, prompt, body, shape, limit = cn.request(book,rows,start,end,MODEL)
    split = key(["incomplete-generation",handle])
    current()
    receipt = reader.store.get(split)
    if receipt is None:
        try:
            answer = reader.ask(job,handle,prompt,body,shape,current,limit)
        except ValueError as exc:
            if str(exc) != "incomplete generation":
                raise
            current()
            reader.store.put(split,dict(request=handle,issue="incomplete_generation"))
        else:
            if answer is None:
                return
            result = cn.bind(book,run,rows,start,end,MODEL,labels,answer)
            yield (start,end,handle,key(answer),key(result)),result
            return
    else:
        valid(receipt == dict(request=handle,issue="incomplete_generation"), "split_receipt")
    valid(end-start>=2, "unsplittable")
    mid = (start+end)//2
    offset = start
    for a,b in ((start,mid),(mid,end)):
        for entry, data in annotate(reader,cn,book,run,rows,labels,a,b,current,job):
            yield entry, data
            offset = entry[1]
        if offset < b:
            return


def notes(check, store, role_seal, batches, *, focus=False):
    from catalog.services.retrieval import continuous_notes, continuous_focus
    cn = continuous_focus if focus else continuous_notes
    job = "continuous-focus" if focus else "continuous-notes"
    roles = locked(FOLDER/"roles.json",role_seal)
    valid(roles["plan"] == SEAL, "different_input")
    reader = Reader(check,store,batches)
    summary = {}
    counts = Counter()
    try:
        for n,book,_,run,rows,groups,_,current,cr in selections(check,store,SEAL):
            current()
            labels, handles = relabel(book,rows,groups,cr,roles["replies"],store.get)
            entries, tagged, offset = [], [], 0
            for start,end in groups:
                for entry,result in annotate(reader,cn,book,run,rows,labels,start,end,current,job):
                    valid(entry[0] == offset and offset < entry[1] <= end, "gap")
                    offset = entry[1]
                    counts.update(requests=1, empty=int(result["empty"]), candidates=len(result["nodes"]),
                                  held=len(result["holds"]), sentences=entry[1]-entry[0])
                    entries.append(list(entry))
                    tagged.append(result)
                    if not len(entries)%4:
                        print("pass",n,offset,len(rows),dict(counts),flush=True)
                if offset < end:
                    print("paused at batch bound",n,offset,len(rows),dict(counts),flush=True)
                    return
            current()
            valid(offset == len(rows), "incomplete")
            notebook = cn.project(book,tagged)
            summary[str(n)] = dict(roles=handles,entries=entries,graph=key(notebook.dependency_map()))
            print("volume",n,len(notebook.notes),"notes",len(notebook.proofs),"dependencies",flush=True)
    finally:
        reader.finish()
    current()
    valid(sorted(roles["replies"])==sorted(h for r in summary.values() for h in r["roles"]), "role_scope")
    report = dict(roles=role_seal, model=MODEL, books=summary, counts=dict(counts),
                  protocol=sha(Path(cn.__file__)), bind=sha(Path(continuous_notes.__file__)),
                  state="unreviewed", job=job)
    print(job,freeze(FOLDER/("focus.json" if focus else "notes.json"),report),dict(counts),flush=True)


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("roles")
    parser.add_argument("--focus",action="store_true")
    parser.add_argument("--batches", type=int, choices=range(13), default=0)
    args = parser.parse_args()
    safe(lambda:guarded("continuous-focus" if args.focus else "continuous-notes",
                         lambda check,store:notes(check,store,args.roles,args.batches,focus=args.focus)))
