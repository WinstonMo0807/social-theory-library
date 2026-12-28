"""Question-only execution. Use the existing frozen same-shelf driver and patched Go probe."""
from pathlib import Path
import sys
from unittest.mock import patch

from d2_return_questions import PLAN, FOLDER, key, locked, valid, sha, safe
from d2_unseen import ST, freeze, desk
import d2_title_matrix as matrix
import d2_title_live as live

LOCK = "ef749ed81e143a3b1576cf2ca13518df9a55c6c73bd4e3a13d2cfd382b7e08b1"
ORIGINAL = matrix.fingerprint
POLICY = dict(arms=["A","B","C","D","D2","HTTP"], scope=58, questions=24,
              first="offset of named form in first sentence", second="same literal form in distant sentence",
              metrics=["first","top3","top20","both20","page20","whole20","mrr20","pool","raw"],
              extra="unchanged top three plus up to three source-only sentences, vs first six",
              controls="all and no consecutive 8 characters shared by question and first line",
              retained="all; no title filter; blank human labels; unopened question and passage identities",
              interpretation="known location only; not truth, relevance, reader intent, or author attribution")


def fingerprint(check):
    code = ST/"api/catalog/services/retrieval"
    path = ST/"evals/weknora"
    sources = [path/("d2_return_"+name+".py") for name in ("sample","questions","matrix","context","score")]
    sources.extend(code/(name+".py") for name in ("argument_return","scholarly_context","term_navigation",
                                                 "section_recall","academic_exact"))
    return key([ORIGINAL(check),LOCK,PLAN,POLICY,[sha(f) for f in sources]])


def start():
    desk.verify_directory(FOLDER)
    lock = locked(FOLDER/"questions.lock.json",LOCK)
    valid(lock["plan"]==PLAN and lock["code"]==sha(ST/"evals/weknora/d2_return_questions.py"),
          "unrecognized question set")
    freeze(FOLDER/"policy.json",POLICY)
    if len(sys.argv)==1:
        with patch.object(sys,"argv",[sys.argv[0],LOCK]), patch.multiple(matrix,FOLDER=FOLDER,
                fingerprint=fingerprint):
            matrix.run()
    else:
        seal,results = sys.argv[1:]
        valid(locked(FOLDER/"seal-v2.json",seal)["lock"]==LOCK and
              locked(FOLDER/"results.json",results)["seal"]==seal,"wrong_arm")
        with patch.multiple(live,FOLDER=FOLDER,fingerprint=fingerprint):
            live.run("return-live",live.exercise)


if __name__=="__main__":
    safe(start)
