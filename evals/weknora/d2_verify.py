"""Handoff check for the local evidence chain. No queries, inference, logins or writes to STL."""
import os

from d2_compare import STUDY, fingerprint, sha
from d2_inventory import BASE, SHA, SHELF, TrialGuard, read_locked
from d2_work import shelf,desk

SNAPSHOTS={
    "audit":"0f1c106bbc06089da82dd2f20d99764e6a6b9ea1f23791c50783183c046b032f",
    "leaves":"11d280cf44b55f6cc9a405dfb3b369ecaaa599f53f1b2ed25f1944cce22e7582",
    "mentions":"e33fa58d717785a1040b2de4430e68616a15cd92eaf0575efd50aa2421dd4926",
    "links":"410511dedac80bfd91c2192f28e29daa7747f8b116c2b200d64ece90ee1392a0",
    "notebook":"33d54597a5bb0f8530709fc28d5edef971132153eae113e8aa396b21f2bc1150",
    "packets":"c0a1a8ca00d1d83147300f4aa775a9fa510046d60640d64713b89698a48761a4",
}
SCHEDULE="e07c1825503a273a1713b2c7fae1bba3b3efa05b4a8b108800884dcc19a90774"
FILES={
    "study-v1.json":STUDY,
    "inventory-v1-seal.json":"12d66c6c1fae856016c081e013885f054449f705177c0bde171b674f5c9b178c",
    "keyword-v1-locked.json":"252cdef289d699cf6fc415e42970a49afec0490825ca08787971c6a837886363",
    "miss-stages-v1.json":"fa2f0814eef79a2446d156ad95c6aaacd404b7cb3a09b1c3fec960f2577fdc8b",
    "literal-service-v1.json":"c3c1ef507be460ce45183fc9c9b6a88526f81b209ba617eaf098a090ff290354"
}


def verify(check):
    items,_,scope=shelf(check)
    from catalog.services.academic_reading import digest,ensure
    from catalog.services.academic_links import vocabulary,MentionIndex
    from catalog.services.academic_units import PROMPT,VERSION
    from theory_jobs import Archive
    check()
    code=fingerprint(check)
    ensure(sha(SHELF)==SHA and all(sha(BASE/p)==k for p,k in FILES.items()),"changed_receipt")
    study=read_locked("study-v1.json",STUDY)
    for field,file in (("questions","questions"),("review","review"),("location","location"),
                       ("references","location-key")):
        ensure(sha(BASE/f"{file}-v1.json")==study[field],"question_drift")
    vocab=MentionIndex(vocabulary({i["work"] for i in items})).fingerprint
    with Archive(BASE/"artifacts") as archive:
        visited=set()
        def get(key):
            check()
            row=archive.get(key)
            ensure(row is not None,"missing_receipt")
            visited.add(key)
            return row
        schedule=get(SCHEDULE)
        ensure(digest(schedule)==SCHEDULE and sorted(r["edition"] for r in schedule)==list(range(1,59)),
               "bad_schedule")
        plans={r["edition"]:r for r in schedule}
        for name,key in SNAPSHOTS.items():
            report=get(key)
            ensure(report["mode"]==name and digest(report)==key and report["scope"]==SHA
                   and len(report["keys"])==58,"bad_snapshot")
            if "lexicon" in report:
                ensure(report["lexicon"]==vocab,"vocabulary_changed")
            if "backlinks" in report:
                ensure(digest(get(report["backlinks"]))==report["backlinks"],"reverse_index")
            for n,k in enumerate(report["keys"],1):
                obj=get(k)
                entry=plans[n]
                if name=="audit":
                    ensure(digest(obj)==entry["plan"] and obj["source"]["scope"]==items[n-1]["scope"],"wrong_book")
                if name=="packets":
                    ensure(obj["protocol"]==VERSION and obj["prompt"]==digest(PROMPT) and
                           len(obj["queue"])==entry["windows"],"packet_drift")
                if name=="leaves":
                    ensure(len(obj["by_order"])==entry["leaves"],"leaf_drift")
                if name=="notebook":
                    ensure(obj["snapshot"]==entry["snapshot"] and obj["lexicon"]==vocab,"note_drift")
            scope()
        selected=read_locked("inventory-v1-seal.json",FILES["inventory-v1-seal.json"])
        control=get(selected["receipt"])
        ensure(digest(control)==selected["receipt"] and len(control["receipts"])==58,"wrong_inventory")
        for key in control["receipts"]:
            get(key)
        service=read_locked("literal-service-v1.json",FILES["literal-service-v1.json"])
        ensure(service["hits"]==control["hits"] and len(service["batches"])==29,"literal_replay")
        for key in service["batches"]:
            get(key)
        scope()
        return dict(verified_objects=len(visited),books=len(items),stages=len(SNAPSHOTS),
                    baseline=code["history"],sealed_questions=True,model_calls=0)


if __name__=="__main__":
    os.umask(0o077)
    desk.verify_directory(BASE)
    with TrialGuard(BASE,"d2-handoff") as guard:
        print(verify(guard.check))
