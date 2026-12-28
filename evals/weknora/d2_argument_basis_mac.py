"""Where does the reader have to look to see wording omitted from the direct evidence?
Count literal markers in distinct zones, never classify the meaning of those markers.
"""
from collections import Counter,defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from pressure_guard import TrialGuard


def contains(keys,refs,word):
    return all(any(s["page_id"]==part["page_id"] and s["start"]<=part["start"] and
                   s["end"]>=part["end"] for key in keys for s in refs[key]["segments"])
               for part in word["segments"])


def audit(monitor,base,root):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    import ordered_units_desk as app
    import compilation_status as console
    from catalog.services.academic_reading import ensure
    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and all(
        Path(m.__file__).resolve().is_relative_to(root) for m in (app,app.compare,app.review_cues,app.oc)),
        "outside_bundle")
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        ensure(cur.fetchone()[0]=="on","database")
    def check():
        monitor.check()
        if console.request(base)!="release":
            raise InterruptedError
    check()
    staff=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    old=app.current()
    fresh=app.increment(old)
    head,reviewed=app.review_head(old[0],old[2])
    ensure(fresh and fresh[0]["checkpoint"]==os.environ["COMPARE_CHECKPOINT"] and
           head["checkpoint"]==os.environ["REVIEW_CHECKPOINT"] and old[1]["checkpoint"]==os.environ["CHECKPOINT"],
           "changed_input")
    catalog=app.read("discourse-1/chapter-catalog.json",app.MANIFEST)["editions"]
    selected=sorted(fresh[2]["books"])
    statuses,books=app.allowed(staff,catalog,selected)
    totals=Counter()
    groups=defaultdict(Counter)
    for ed in selected:
        book=app.authorized_volume(books[ed],statuses,check)
        records,notes=app.rebuild(book,catalog[ed],fresh,check)
        origins={x["id"]:x for x in records}
        replies=app.review.reopen(book,records,reviewed["books"][ed]["bindings"],
                                  reviewed["model"],app.artifact,check)
        queue=app.artifact(fresh[3]["index"][ed]["queue"])
        atlas=app.artifact(queue["atlas"])
        pending=set(origins)
        args=book,book.plan(check,780),atlas,queue,records,notes,replies,check
        for data,refs,near in app.compare.passages(*args):
            check()
            pending.remove(data["record"])
            totals.update(passages=1,lines=len(data["sentences"]),proposals=len(data["proposals"]))
            for uid,row in data["proposals"].items():
                unit=notes.graph.nodes[uid]
                first=set(row["before"])
                second=set(row["after"] or [])
                moved=row["after"] is not None and not first & second
                bins=["all","rechecked" if row["review"] else "waiting"]
                if moved:
                    bins.append("moved")
                if not unit["scope"].strip():
                    bins.append("scope_blank")
                if "changed_voice" in row["flags"]:
                    bins.append("changed_voice")
                spots=defaultdict(list)
                for parent,values in data["markers"].items():
                    for kind,key in values:
                        word=refs[key]
                        book.verify(word)
                        zone=0 if contains(first,refs,word) else 1 if contains(second,refs,word) else (
                            2 if parent in data["sentences"] else 3)
                        spots[kind].append(zone)
                for label in bins:
                    counts=groups[label]
                    counts.update(proposals=1,scope_blank=int(not unit["scope"].strip()),
                                  revisiting=int(bool(unit["revisit"])),
                                  voice_located=int(row["speaker_line"]),scope_located=int(row["scope_line"]))
                    for kind,zones in spots.items():
                        counts[kind+"_"+("initial","alternative","passage","adjacent")[min(zones)]]+=1
        for key in pending:
            item=origins[key]
            ensure(not item["entries"],"missing_proposal")
            totals.update(no_draft=1,other_lines=len(item["coverage"]),holds=len(item["holds"]))
            for ref in item["context"]:
                book.verify(ref)
    ensure(totals["proposals"]==fresh[2]["counts"]["proposals"] and
           groups["rechecked"]["proposals"]==old[2]["counts"]["proposals"] and
           groups["all"]["revisiting"]==groups["rechecked"]["revisiting"]+groups["waiting"]["revisiting"] and
           totals["lines"]+totals["other_lines"]==fresh[2]["counts"]["covered"] and
           app.allowed(app.current_operator(staff),catalog,selected)==(statuses,books)
           and app.current()[:2]==old[:2] and app.increment(old)==fresh
           and app.last(app.REVIEW_LOG)==head,"changed_access")
    check()
    return dict(program=sha256(Path(__file__).read_bytes()).hexdigest(),package=root.parent.parent.parent.name,
                candidate=fresh[0]["checkpoint"],review=head["checkpoint"],reading=old[1]["checkpoint"],
                counts=totals,groups=groups,state="word_locations_only")


if __name__=="__main__":
    base=Path.home()/".local/share/stl/weknora-standard/d2-20261225"
    with TrialGuard(base,"argument-basis") as guard:
        result=audit(guard,base,Path(os.environ["ST"]).resolve())
        out=base/f"argument-basis-{time.time_ns()}.json"
        with out.open("x") as stream:
            json.dump(result,stream,sort_keys=True)
        print(out.name,sha256(out.read_bytes()).hexdigest(),result["counts"],result["groups"]["moved"])
