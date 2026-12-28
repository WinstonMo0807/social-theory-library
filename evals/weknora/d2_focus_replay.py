"""Run the frozen branch and matrix under one original archive writer lock.

The matrix owns the lock. The nested reader of already sealed keyword results
needs only get(). Never skip a competing writer or open a second writer.
"""
from pathlib import Path
import threading
from unittest.mock import patch

from d2_focus import ROOT, BASE, sha, freeze, valid, safe, main


def shared_archive(original):
    local=threading.local()

    class ReadOnly:
        def __init__(self, owner):
            self.get=owner.get

    class SingleArchive(original):
        def __enter__(self):
            owner=getattr(local,"owner",None)
            if owner is not None:
                valid(owner.root==self.root==BASE/"artifacts","unexpected nested archive")
                self.borrowed=True
                return ReadOnly(owner)
            self.borrowed=False
            value=super().__enter__()
            local.owner=self
            return value

        def __exit__(self,*args):
            if not self.borrowed:
                try:
                    return super().__exit__(*args)
                finally:
                    del local.owner

    return SingleArchive


from d2_focus import retrieve as original_retrieve


def retrieve(check,*args):
    run_trial=original_retrieve
    from d2_work import shelf
    shelf(check)
    import theory_jobs
    receipt=dict(program=sha(Path(__file__)),archive=sha(Path(theory_jobs.__file__)),
                 seal=sha(ROOT/"seal.json"),branch=sha(ROOT/"branch.json"))
    print("replay",freeze(ROOT/"launch.json",receipt),flush=True)
    with patch.object(theory_jobs,"Archive",shared_archive(theory_jobs.Archive)):
        run_trial(check,*args)


def run():
    import d2_focus
    with patch.object(d2_focus,"retrieve",retrieve):
        main()


if __name__=="__main__":
    safe(run)
