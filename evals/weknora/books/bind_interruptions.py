"""Link a verified audit to the Mac desk without writing text or editing any reading."""
from argparse import ArgumentParser, Namespace
from pathlib import Path

from books import pass_audit, shelf_step, compile_book
from contexts.session import protected, safe
from d2_discourse_plan import BASE,desk,key,sha,valid


def attach(check,store,uid):
    from catalog.services.research import reading_interruptions as gap
    fetch = compile_book.fetcher(store)
    audit = fetch(uid)
    valid(audit["program"]==sha(Path(pass_audit.__file__)), "old_rules")
    plan,items,access,receipt,current = shelf_step.prepare(
        check,store,Namespace(after=audit["source"],resume=None))
    scope = {k:plan[k] for k in ("source","knowledge","layout")}
    wanted = gap.inventory(audit,**scope)
    for n,entries in wanted.items():
        check()
        item = items[n-1]
        part = fetch(receipt["books"][item["edition"]])
        from catalog.services.academic_reading import authorized_volume
        volume = authorized_volume(item,access,check)
        rows = list(gap.cards(volume,part,entries,fetch,"",check))
        valid(len(rows)==len(entries), "missing_range")
    record = dict(scope,state=gap.VERSION,checkpoint=uid)
    current()
    last = desk.last(BASE/gap.STATUS)
    if not record.items()<=last.items():
        desk.append(BASE,gap.STATUS,record)
    current()
    valid(record.items()<=desk.last(BASE/gap.STATUS).items(),"lost_audit")
    print("interruptions",key(record),len(wanted),len(audit["interruptions"]),
          audit["counts"].get("blocked_single",0),flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--audit",required=True)
    args = cli.parse_args()
    safe(lambda:protected("bind-interruptions",False,lambda check,store:attach(check,store,args.audit)))
