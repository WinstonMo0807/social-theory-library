"""Check every Mac edition link against the signed-in, current public source, without exporting any quote."""
from pathlib import Path
import sys
import time
from urllib.parse import parse_qs,urlparse

from deep_read import BASE,TrialGuard
from d2_voice_control import protection
from d2_prefix import safe
from d2_unseen import valid,sha


def verify(check):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    root=Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"
    target=Path(sys.argv[1]).resolve(strict=True) if len(sys.argv)>1 else root
    for filename in ("bridge.py","edition_desk.py","context_desk.py","weknora_control.py"):
        valid(sha(target/filename)==sha(root/filename),"candidate")
    sys.path.insert(0,str(target))
    import edition_desk as desk
    if target!=root:
        import context_desk
        from catalog.services.retrieval import academic_exact,locators,research_review
        valid(all(Path(m.__file__).resolve().is_relative_to(target)
                  for m in (desk,context_desk,academic_exact,locators,research_review)),"module_root")
    from catalog.services.knowledge_sources import digest
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        valid(cursor.fetchone()[0]=="on","database")
    users=get_user_model().objects
    admin=users.get(username="stl-test-admin",is_active=True)
    reader=users.get(username="stl-test-reader",is_active=True)
    for fn in (lambda:desk.route(reader),lambda:desk.resolve(reader,[1])):
        try:
            fn()
        except PermissionError:
            continue
        raise ValueError("permissions")
    for value in (0,-1,True,629,"1"):
        try:
            desk.resolve(admin,[value])
        except ValueError:
            continue
        raise ValueError("segment bounds")
    seal=desk.binding()
    valid(desk.route(admin)==seal["binding"]["kb"],"target")
    ref,=[v for v in desk.artifact(seal["manifest"])["books"].values() if v["document"]==seal["document"]]
    plan=desk.artifact(ref["key"],ref["body"])
    src=plan["info"]["source"]
    rows=[r for group in plan["groups"] for r in group["rows"]]
    seen=set()
    pages=set()
    for i in range(0,len(rows),32):
        check()
        part=rows[i:i+32]
        reply=desk.resolve(admin,list(range(i+1,i+len(part)+1)))
        for j,(entry,record) in enumerate(zip(part,reply,strict=True)):
            key,n,a,b,anchor,checksum,_=entry
            link=urlparse(record["url"])
            valid(key not in seen and record["number"]==i+j+1 and record["title"] and type(record["label"]) is str
                  and (n,a,b,checksum)==(record["physical"],record["start"],record["end"],digest(record["quote"]))
                  and link.scheme=="https" and link.netloc=="books.winstonmo.com" and link.path=="/reader/"+src["asset"]
                  and parse_qs(link.query,strict_parsing=True)==dict(page=[str(n)],anchor=[anchor],revision=[src["rev"]])
                  and not link.fragment,"url")
            seen.add(key)
            pages.add(n)
        time.sleep(.15)
    valid(len(seen)==628,"total")
    print("signed_in",len(seen),"pages",len(pages),"reader_denials",2,"invalid",5,"packaged",target!=root)


if __name__=="__main__":
    with TrialGuard(BASE,"edition-reader") as monitor:
        safe(lambda:verify(lambda:protection(monitor.check)))
