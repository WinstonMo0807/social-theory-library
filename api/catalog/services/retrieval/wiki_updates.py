"""Append one verified change to a private, machine-owned native Wiki.

Each receipt commits to the preceding receipt, the rendered body and its
dependencies. The existing delivery engine still checks remote ownership,
all versions, the service's revision precondition and lost acknowledgements.
"""
from ..academic_reading import digest, ensure
from .wiki_delivery import advance


def synchronize(desired, journal, native, fresh):
    """Caller owns the writer lock. Never resend historical material to recreate a page."""
    spec, live = desired["spec"], desired["draft"]
    ensure(live["status"] == "draft" and live["publication_eligible"] is False
           and live["retrieval_eligible"] is False and live["content"].strip()
           and live["revision"] == digest([live["content"], live["dependencies"]]), "invalid_draft")
    authority = digest([native.kb, desired])
    ensure(fresh() == authority, "authority_changed")
    remote = native.read()
    n = remote["version"] if remote is not None else 0
    ensure(type(n) is int and n >= 0 and (remote is not None) == (n > 0), "unexpected_version")
    ensure(journal.read(n+1, "verified") is None, "missing_or_replaced_page")
    pending = journal.read(n+1, "intent")
    heads = [digest(["continuous-wiki-1", native.kb, spec])]
    versions, proofs = [], []

    def include(body, proof):
        versions.append(dict(content=body, status="draft", publication_eligible=False, retrieval_eligible=False))
        proofs.append(proof)
        heads.append(digest([heads[-1], len(versions), digest(body), proof]))

    for i in range(1, n+1):
        attempt = journal.read(i, "intent")
        ensure(attempt and attempt["version"] == i, "missing_intent")
        row = remote if i == n else native.history(i)
        include(row["content"], attempt["proof"])
        ensure(attempt["projection"] == heads[i], "altered_history")
    proof = digest(live["dependencies"])
    if not n or versions[-1]["content"] != live["content"]:
        include(live["content"], proof)
    else:
        ensure(proof == proofs[-1] and pending is None, "ambiguous_revision")

    # The closed-plan sender uses one digest for the current attempt. Expose
    # each local receipt in that scope only after verifying its immutable prefix.
    plan = dict(spec=spec, versions=versions)
    pin = digest([native.kb, plan])

    class Prefix:
        def read(self, i, kind):
            saved = journal.read(i, kind)
            if saved is None:
                return None
            ensure(saved["projection"] == heads[i] and saved["proof"] == proofs[i-1],
                   "different_prefix")
            return {k: saved[k] for k in ("page", "version")} | {"projection": pin}

        def put(self, i, kind, receipt):
            ensure(receipt["projection"] == pin and (kind != "intent" or i == n+1), "history_replay")
            journal.put(i, kind, dict(receipt, projection=heads[i], proof=proofs[i-1]))

    def recheck():
        ensure(fresh() == authority, "authority_changed")
        return pin

    return advance(plan, Prefix(), native, recheck)
