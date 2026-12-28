"""Fifth study. Freeze two research requirements per question independently of rankings.

Only this single foreground CLI may temporarily set the old modules' paths.
Prior input files and old results are never rewritten. The retrieval path
never reads the question-to-requirements mapping or the expected works.
"""
from contextlib import contextmanager
from pathlib import Path
import time
from unittest.mock import patch

from contexts import preflight
from contexts.batch_guard import BatchGuard
from scholar import theory_receipts, theory_replication as prior
from scholar.edition_trial import BASE, desk, key, sha, valid

VERSION = "scholar-5"
ROOT = BASE/"scholar-trial-5"
SOURCE = BASE/"scholar-source-5"
PREVIOUS = (*prior.PREVIOUS, (prior.ROOT, theory_receipts.PLAN))
INPUTS = {
    "prompts.tsv":"f65ff8dd96d29113de028f2e8927ff5b30b55214ce3b21364b22406c04546785",
    "parallels.tsv":"adbb5bfc847dfec92e2a36c79904d08d801a29dd2c09b3c2c9cccfe3622f2048",
}
REQUIREMENTS = "7e276b7a212e0b2005268cce76ea0cc136343d17632972f4aa1c8e3078697503"
RULE = dict(prior.RULE, version=VERSION, excluded=663, inputs=INPUTS,
            prior_plans=[stamp for _,stamp in PREVIOUS],
            purpose="source, attribution, conditions and paired arguments on new research questions",
            requirements=REQUIREMENTS,
            review_unit="two separately located requirements per question, shared by matched variants",
            evaluation="keep arm scores, optional context, missing evidence and work exposure separate",
            completion="a whole answer needs both requirements, independent proof of voice and scope",
            context="top 3 first, one anchor at a time, no new vote, only material from the same revision",
            negatives="review sufficiency; no presumed absence, no forced positive work or answer",
            blind="catalogue authored by assistant, no reader labels or previous result inspection for tuning")
old_pin = prior.pin


def pin(check):
    # This checksum commits to the obligations without loading them in the ranking path.
    return key([old_pin(check),RULE,sha(Path(__file__)),sha(Path(preflight.__file__)),
                sha(Path(theory_receipts.__file__))])


def criteria(text):
    result = {}
    for n, row in enumerate(text.splitlines(),1):
        parts = row.split("\t")
        valid(len(parts)==3 and parts[0]==str(n) and parts[1]!=parts[2] and all(
              v.strip()==v and 2<=len(v)<=160 for v in parts[1:]),"malformed_requirements")
        result[n] = parts[1:]
    valid(len(result)==40, "incomplete_requirements")
    return result


def checked_criteria():
    desk.verify_directory(SOURCE)
    path = SOURCE/"obligations.tsv"
    valid(path.is_file() and not path.is_symlink() and not path.stat().st_mode & 0o077
          and path.stat().st_size<100000,"private_requirements")
    from hashlib import sha256
    raw = path.read_bytes()
    valid(sha256(raw).hexdigest()==REQUIREMENTS, "changed_requirements")
    return criteria(raw.decode("utf-8"))


def gate(read, probe, paused, healthy, now=time.monotonic):
    """Runs under TrialGuard's own lock, even during model startup and server waits."""
    due = 0
    def poll():
        nonlocal due
        level = read()
        if level != 1 or now() < due:
            return level
        try:
            reason = paused()
            if not reason and not healthy():
                reason = "continuity"
        except (OSError,ValueError,TypeError,RecursionError):
            reason = "unavailable"
        if reason:
            probe.reason = "idle_or_budget"
            probe.cause = reason
            return "paused"
        due = now()+1
        return level
    return poll


class StudyGuard(BatchGuard):
    def __init__(self, base, stage, *, read):
        from books.shelf_session import scheduled_pause
        super().__init__(base,stage,read=read)
        self.read = gate(read,self.probe,scheduled_pause,preflight.continuity)


@contextmanager
def experiment():
    with patch.multiple(prior, VERSION=VERSION, ROOT=ROOT, SOURCE=SOURCE, PREVIOUS=PREVIOUS,
                        RULE=RULE, INPUTS=INPUTS, pin=pin, BatchGuard=StudyGuard):
        yield


def run(args):
    if args.mode == "seal":
        checked_criteria()
    preflight.main(args.mode=="retrieve")
    return original_run(args)


original_run = prior.run
if __name__=="__main__":
    with experiment(), patch.object(prior,"run",run):
        prior.cli()
