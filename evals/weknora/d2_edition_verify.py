"""Reconstruct a stopped run's next edition from sealed receipts. No inference or data transmission."""
from collections import Counter
from pathlib import Path
import uuid

import d2_edition_codec as codec
from d2_discourse_plan import guarded
from d2_unseen import SHA,shelf,valid,sha
from d2_prefix import safe

REPORT="fb61159de2b82c04892aedf855da94708b68467530168605125ce8b2e55dc657"


def inspect(check,store):
    from readonly import g
    from catalog.services.academic_reading import digest
    from catalog.services.retrieval.compiled_evidence import identity
    from catalog.services.retrieval import edition_bundle as eb

    items,access,current=shelf(check)
    report=store.get(REPORT)
    manifest=store.get(codec.MANIFEST)
    valid(digest(report)==REPORT and digest(manifest)==codec.MANIFEST and manifest["scope"]==SHA and
          report["source"]==codec.MANIFEST and not report["stored"] and not manifest["upload_authorized"] and
          report["code"]==sha(Path(codec.__file__)) and report["codec"]==sha(codec.EXE)==codec.BINARY and
          manifest["code"]==[sha(Path(p)) for p in (codec.plans.__file__,eb.__file__)],"provenance")
    statuses=Counter()
    history=set()
    batches=set()
    checked=[]
    totals=Counter()
    for item in items:
        current()
        ed=item["edition"]
        pointer=manifest["books"][ed]
        plan=store.get(pointer["key"])
        valid(identity(plan)==pointer["body"] and plan["info"]==codec.plans.snapshot(g,item)
              and plan["source_complete"] and plan["info"]["source"]["access"] in access,"plan")
        document=str(uuid.uuid5(uuid.NAMESPACE_URL,plan["info"]["document"]))
        handle,sig=report["books"][document]
        valid(handle==digest(["codec-1",codec.MANIFEST,report["code"],report["codec"],pointer]),"job")
        result=store.get(handle)
        valid(identity(result)==sig and result["document"]==document and not result["published"]
              and not result["stored"],"unexpected write")
        stats=result["counts"]
        valid(stats["windows"]==plan["info"]["expected"]==sum(len(g["rows"]) for g in plan["groups"])
              and stats["replayed"]==len(plan["groups"][0]["rows"]),"coverage")
        for (stamp,body),part in zip(result["batches"],plan["groups"],strict=True):
            valid(stamp==part["id"]==digest([plan["info"],part["rows"]]) and stamp not in batches
                  and len(body)==64,"duplicate or changed batch")
            batches.add(stamp)
        for old in plan["historical"]:
            valid(old["id"] not in history,"duplicate history")
            history.add(old["id"])
            same=[j for j in plan["history"] if j["same_revision"] and j["id"]==plan["info"]["job"]]
            job,=same
            statuses["current_job_interval"]+=job["since"]<=old["created"]<=job["updated"]
        totals.update(stats)
        checked.append(handle)
    valid(len(batches)==totals["batches"] and totals==report["counts"] and
          len(history)==manifest["counts"]["legacy"] and len(set(checked))==len(report["books"])==58,"aggregate")
    current()
    print("read-only",len(checked),"historical",len(history),dict(statuses),dict(totals))


if __name__=="__main__":
    safe(lambda:guarded("verify-edition-codec",inspect))
