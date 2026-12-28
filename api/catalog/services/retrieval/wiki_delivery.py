"""Versioned, retryable delivery of one reviewed *machine-owned* projection to an isolated Wiki.

The caller holds an exclusive writer lock. Journal keys are local and append-only.
The sender must use the native revision precondition and recheck access before I/O.
"""
from ..academic_reading import digest, ensure


def advance(plan, journal, native, fresh):
    """Finish one outstanding revision. Reconcile a lost response before attempting any write."""
    versions = plan["versions"]
    spec = plan["spec"]
    meta = spec["page_metadata"]
    ensure(versions and spec["status"] == "draft" and meta["origin"] == "stl_machine_draft"
           and meta["protocol"] == "d2-passage-1" and spec["slug"] == "stl-d2-auto-"+meta["projection"][:24]
           and all(not v["retrieval_eligible"] and not v["publication_eligible"]
                   and v["status"] == "draft" and v["content"].strip() for v in versions),
           "unavailable_plan")
    pin = digest([native.kb, plan])

    def inspect(row, number, previous=None, history=False):
        ensure(row and row["version"] == number and type(number) is int and 1 <= number <= len(versions)
               and row["knowledge_base_id"] == native.kb and row["content"] == versions[number-1]["content"]
               and all(row[k] == spec[k] for k in ("slug","title","page_type","status"))
               and not row.get("summary") and not row.get("aliases")
               and row["edit_source" if history else "last_edit_source"] == "pipeline"
               and row["editor_id" if history else "last_editor_id"], "foreign_version")
        identity = row["page_id" if history else "id"]
        ensure(identity and (previous is None or identity == previous), "page_changed")
        if not history:
            ensure(row["page_metadata"] == meta and not any(row.get(k) for k in
                   ("chunk_refs","source_refs","parent_slug","folder_id","out_links","in_links")), "changed_links")
        return identity

    def receipt(j, page):
        return dict(projection=pin, version=j, page=digest(page) if page else None)

    def checked():
        ensure(fresh() == pin, "authority_changed")

    checked()
    current = native.read()
    n = current["version"] if current else 0
    ensure(type(n) is int and 0 <= n <= len(versions) and (n > 0) == (current is not None), "unexpected_version")
    page = inspect(current,n) if n else None
    for i in range(1,len(versions)+1):
        attempt, ack = journal.read(i, "intent"), journal.read(i, "verified")
        if i > n:
            ensure(ack is None and (attempt is None or (i == n+1 and attempt == receipt(i,page))),
                   "missing_or_replaced_page")
        else:
            ensure(attempt == receipt(i, page if i>1 else None)
                   and (ack == receipt(i,page) or (i == n and ack is None)), "foreign_or_unconfirmed")
            if i < n:
                inspect(native.history(i), i, page, True)
    if n and journal.read(n,"verified") is None:
        checked()
        ensure(native.read() == current, "changed_after_write")
        journal.put(n, "verified", receipt(n,page))
        return "recovered"
    if n == len(versions):
        checked()
        return "complete"
    checked()
    journal.put(n+1,"intent",receipt(n+1,page))
    ensure(native.read() == current, "changed_before_write")
    checked()
    saved = native.apply(spec, versions[n]["content"], n)
    identity = inspect(saved,n+1,page)
    inspect(native.read(),n+1,identity)
    for i in range(1,n+1):
        inspect(native.history(i),i,identity,True)
    checked()
    journal.put(n+1,"verified",receipt(n+1,identity))
    return "written"
