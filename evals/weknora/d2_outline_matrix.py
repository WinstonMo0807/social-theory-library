"""Pass only queries and frozen identity digests to the existing five-way isolated runner."""
from pathlib import Path
import sys
from unittest.mock import patch

import d2_title_matrix as frozen
from d2_outline_questions import FOLDER,VERSION,MODEL,SHELF,safe,sha,key,locked,valid,desk

prior=frozen.fingerprint


def fingerprint(check):
    root=Path(__file__).resolve().parent
    names=["d2_outline_questions","d2_outline_matrix","d2_outline_score","d2_paired_queue",
           "d2_four","d2_discourse","d2_comparison_sample","d2_comparison_matrix"]
    return key([VERSION,SHELF,MODEL,prior(check),[sha(root/(s+".py")) for s in names]])


def run():
    desk.verify_directory(FOLDER)
    lock=locked(FOLDER/"questions.lock.json",sys.argv[1])
    data=locked(FOLDER/"plan.json",lock["plan"])
    with frozen.TrialGuard(FOLDER,"outline-preflight") as monitor:
        def check():
            frozen.protection(monitor.check)
        valid(data["code"]==fingerprint(check) and data["scope"]==SHELF and data["model"]==MODEL,"drift")
        queries=locked(FOLDER/"queries.json",lock["questions"])
        valid(len(queries)==24 and all(key(["trial-2",text])==qid for qid,text in queries.items()),"queries")
    with patch.multiple(frozen,FOLDER=FOLDER,fingerprint=fingerprint):
        frozen.run()


if __name__=="__main__":
    safe(run)
