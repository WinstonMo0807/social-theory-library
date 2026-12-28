"""Frozen correction to first-pass accounting for the excerpt control. Never opens targets."""
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import d2_route_matrix as matrix
from d2_route_questions import ROOT, locked, key, sha, freeze, guarded, valid, desk, safe

CONTROL = "48a87cfa6582521c82cfc141a0e622af5ccf5b1e004671b35a2746d4d86c35de"
CHAPTER = "db947557465edae0fcb3f68418a495c9aa0a54bb38ba7ec6ce8f06a61a996881"
FOLDER = ROOT / "excerpt"


def correction():
    return dict(control=CONTROL, chapter=CHAPTER, runner=sha(Path(__file__).resolve()),
                reservation=sha(matrix.ST/"api/catalog/services/retrieval/route_budget.py"),
                rule="preserve an existing winner only when eviction by novel leads would abort")


def validate(check, store, *, complete=False):
    desk.verify_directory(ROOT)
    desk.verify_directory(FOLDER)
    check()
    locked(ROOT/"chapter"/"results.json", CHAPTER)
    data = locked(FOLDER/"seal.json", CONTROL)
    queries = locked(FOLDER/"queries.json", data["questions"])
    valid(data["code"] == matrix.pin(check) and len(queries)==24, "drift")
    before, after = {}, []
    for qid in queries:
        check()
        handle = key(["paired-retrieval-1", CONTROL, qid, data["index"]["updatedAt"]])
        row = store.get(handle)
        if row is None:
            continue
        valid(row["query"]==qid and row["seal"]==CONTROL, "changed")
        if "correction" not in row["route"]:
            before[handle] = key(row)
        else:
            after.append(row["route"])
    valid(len(before)==2 and (not complete or len(after)==22), "interruption")
    receipt = freeze(FOLDER/"reservation.json", dict(before=before, **correction()))
    valid(all(r["correction"]==receipt for r in after), "wrong_version")
    print("amendment",receipt,"old",len(before),"new",len(after),
          "repairs",[x for r in after for x in r["accounting"] if x["protected"]],flush=True)
    return data["lock"],receipt


def run():
    stamps = []
    guarded("reserve-check", lambda check,store: stamps.extend(validate(check,store)))
    lock, receipt = stamps
    prior = matrix.supplement
    frozen = correction()
    def supplement(*args):
        from catalog.services.retrieval import route_budget, route_documents
        valid(correction()==frozen,"changed")
        audit = []
        def observe(record):
            audit.append(record)
            if record["protected"]:
                print("reserved",record,flush=True)
        with patch.object(route_documents, "admit", partial(route_budget.admit, audit=observe)):
            try:
                result = prior(*args)
            except ValueError:
                print("admission aborted",audit,flush=True)
                raise
        return dict(result, correction=receipt, accounting=audit)
    with patch.object(matrix, "supplement", supplement):
        matrix.run(SimpleNamespace(kind="excerpt",lock=lock))
    guarded("reserve-verify",partial(validate,complete=True))


if __name__=="__main__":
    safe(run)
