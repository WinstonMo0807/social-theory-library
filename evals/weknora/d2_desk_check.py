"""Verify the private Mac desk against real sources without submitting first readings."""
from collections import Counter
from hashlib import sha256
import os
from pathlib import Path

from deep_read import BASE, desk
from d2_work import shelf, TrialGuard
from d2_exam import freeze


def run(check):
    _,_,scope=shelf(check)
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services.academic_reading import ensure,digest
    import research_desk
    import blind_review as br
    users=get_user_model().objects.filter(is_active=True)
    admin=users.get(username="stl-test-admin")
    reader=users.get(username="stl-test-reader")
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        ensure(cursor.fetchone()[0]=="on","not_readonly")
    before=sorted(p.name for p in BASE.glob("first-read-*.jsonl"))
    try:
        research_desk.serve(reader,dict(blind=True,index=0))
    except PermissionError:
        pass
    else:
        raise ValueError("reader reached review")
    queue=br.load_queue()
    used=set()
    counts=Counter()
    books=set()
    for i,(q,case) in enumerate(queue):
        # First card of each distinct question. The full pool passes bind_results separately.
        if q in used:
            continue
        scope()
        view=research_desk.serve(admin,dict(blind=True,index=i))
        ensure(set(view)=={"question","id","url","pages","saved","index","total","exact","title"}
               and view["index"]==i and view["total"]==len(queue) and view["saved"] is False
               and view["question"]==q and view["id"]==case["id"] and view["title"]
               and view["pages"]==list(dict.fromkeys(s[0] for s in case["segments"]))
               and view["exact"] and case["anchor"] in view["url"] and case["revision"] in view["url"],
               "wrong_or_unmasked")
        books.add(case["edition"])
        used.add(q)
        counts.update(reopened=1,cross_page=int(len(view["pages"])>1))
    scope()
    ensure(before==sorted(p.name for p in BASE.glob("first-read-*.jsonl")),"unexpected_notes")
    data=dict(counts=counts,study=br.PLAN,masked=br.MASKED,editions=len(books),candidates=len(queue),
              read_only=True,reader_denied=True,source=sha256(Path(br.__file__).read_bytes()).hexdigest())
    print(data,freeze(BASE/("desk-check-"+digest(data)+".json"),data))
    return dict(questions=len(used),candidates=len(queue))


if __name__=="__main__":
    os.umask(0o077)
    desk.verify_directory(BASE)
    with TrialGuard(BASE,"d2-desk") as guard:
        counts=run(guard.check)
    desk.record(BASE,"blind","snapshot",counts)
