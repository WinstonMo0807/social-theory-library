"""Dry-run the D2 editorial handoff using only the local archive and live readable sources.

Never load a model, submit a draft or export a private reading. Recompute the
window, the model-bound ID and all evidence even if a preview already exists.
"""
import argparse
from collections import Counter
import json
import os

from d2_work import BASE, desk, shelf, volume, TrialGuard


def handoff(book, plan, index, model, archive, actor, check):
    from catalog.services.academic_reading import digest, ensure
    from catalog.services.academic_units import bind, packet, schema, VERSION, PROMPT
    from catalog.services.academic_review import from_window
    from catalog.services.academic_notebook import Notebook

    check()
    ensure(type(index) is int and 0<=index<len(plan["parts"]),"outside_volume")
    part=plan["parts"][index]
    data,proofs=packet(book,plan,index)
    key=digest([VERSION,model,book.snapshot,part,PROMPT,schema(len(proofs)),data])
    raw=archive.get(key)
    if raw is None:
        return dict(state="unread",index=index,requests=[])
    response=bind(book,part,raw,proofs,model,key)
    bound=archive.get(digest(["bound",key,VERSION]))
    ensure(bound==response,"incomplete_or_changed_binding")
    revision,entries=from_window(book,plan,index,raw,model,actor)
    ensure(str(revision.pk)==book.source["rev"],"wrong_edition")
    rows={u["id"]:dict(u,edition=book.source["edition"]) for u in response["units"]}
    ensure(set(entries)==(set(rows) if response["status"]=="有成果" else set()),"partial_review")
    notebook=Notebook(rows.values(),{book.source["edition"]:book})
    selected=[]
    for uid,(request,proposals) in entries.items():
        check()
        claim,wiki=proposals
        origin=claim["payload"]["academic_source"]
        ensure(origin["input"]==key and origin["unit"]==uid and wiki["dependencies"]==[claim["id"]],
               "changed_parent")
        ensure(uid in notebook.notes,"note_missing")
        selected.append(dict(unit=uid,request=str(request),payload=digest(proposals),
                             block=notebook.notes[uid],flags=origin["flags"],
                             evidence=origin["proofs"],terms=len(origin["term_locations"])))
    check()
    return dict(state=response["status"],input=key,index=index,requests=selected,
                disposition="requires_editor" if selected else "no_submission",
                withheld=len(rows)-len(entries),graph=digest(notebook.dependency_map()))


def run(edition, start, count, check):
    items,access,scope=shelf(check)
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services.academic_reading import ensure,digest
    from theory_local import Local
    from theory_jobs import Archive
    actor=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    def current():
        scope()
        with connection.cursor() as cursor:
            cursor.execute("SHOW transaction_read_only")
            ensure(cursor.fetchone()[0]=="on","not_readonly")
    current()
    local=Local(check,lambda _:None)
    model=local.digest
    local.http.close()
    with Archive(BASE/"artifacts") as archive:
        book,plan=volume(items[edition-1],access,archive,check,scope)
        rows=[]
        ensure(0<=start<len(plan["parts"]),"outside_volume")
        for index in range(start,min(start+count,len(plan["parts"]))):
            current()
            rows.append(handoff(book,plan,index,model,archive,actor,check))
        current()
        data=dict(version="d2-review-1",model=model,plan=digest(plan),snapshot=book.snapshot,
                  entries=rows,approved=False,writes_to_library=0)
        result=dict(states=Counter(r["state"] for r in rows),
                    pairs=sum(len(r["requests"]) for r in rows),submitted=0)
        if any(r["state"]!="unread" for r in rows):
            result["receipt"]=digest(data)
            archive.put(result["receipt"],data)
        return result


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--edition",required=True,type=int,choices=range(1,59),metavar="1..58")
    parser.add_argument("--start",default=0,type=int,help="zero-based index in the frozen reading plan")
    parser.add_argument("--count",default=1,type=int,choices=range(1,17))
    args=parser.parse_args()
    os.umask(0o077)
    desk.verify_directory(BASE)
    with TrialGuard(BASE,"d2-review") as guard:
        result=run(args.edition,args.start,args.count,guard.check)
    desk.record(BASE,"review","snapshot",dict(edition=args.edition,pairs=result["pairs"]))
    print(json.dumps(result,ensure_ascii=False))
