"""Replay only the original compact reference, as a private project would, without writing a record."""
from collections import Counter
import os
import time

from deep_read import BASE,desk
from d2_exam import freeze
from d2_inventory import read_locked,TrialGuard
from d2_verify import FILES
from d2_work import shelf


def run(check):
    items,access,scope=shelf(check)
    from django.contrib.auth import get_user_model
    from rest_framework.exceptions import ValidationError
    from catalog.services.academic_reading import authorized_volume,ensure
    from reading.academic_reference import research_reference
    from reading import research
    member=get_user_model().objects.only("pk","is_active","is_staff").get(username="stl-test-reader")
    ensure(member.is_active and not member.is_staff,"wrong_role")
    data=read_locked("literal-service-v1.json",FILES["literal-service-v1.json"])
    selected={r["edition"]:r for group in data["hits"].values() for r in group}
    ensure(len(selected)==58,"not_complete")
    counts=Counter()
    for item in items:
        scope()
        book=authorized_volume(item,access,check,raw_only=True)
        original=selected[item["edition"]]
        a,b=next((a,b) for a,b in zip(book.pages,book.pages[1:]) if len(a.text.strip())>=14
                 and len(b.text.strip())>=14 and a.text[-14:].strip() and b.text[:14].strip())
        across=book.evidence([(a.number,len(a.text)-14,len(a.text)),(b.number,0,14)])
        for label,proof in [("single",original),("physical_pair",across)]:
            check()
            result=research_reference(member,book,proof)
            compact=result["reference"]
            ensure("quote" not in compact and all("quote" not in x for x in compact.get("anchors",[])),
                   "unexpected_text")
            resolved=research.resolve_reference(compact,research.citation_reader(member),strict=True)
            ensure(resolved["source_status"]=="available" and
                   resolved["quote"]=="\n".join(book.verify(proof)) and
                   research.compact_reference(resolved)==compact,"cannot_reopen")
            counts[label]+=1
            if label=="single":
                try:
                    research.resolve_reference(dict(compact,content_hash="0"*64),research.citation_reader(member),strict=True)
                except ValidationError:
                    counts["stale_ref_denied"]+=1
                else:
                    raise ValueError("stale_reference")
        scope()
        time.sleep(.09)
    print(dict(counts),freeze(BASE/"selection-replay-v1.json",dict(counts)))


if __name__=="__main__":
    os.umask(0o077)
    desk.verify_directory(BASE)
    with TrialGuard(BASE,"d2-reader") as monitor:
        def guard():
            monitor.check()
            if desk.request(BASE)!="release":
                raise InterruptedError("operator")
        run(guard)
