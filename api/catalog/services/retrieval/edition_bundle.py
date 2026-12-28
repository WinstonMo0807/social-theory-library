"""Read-only edition grouping for the isolated pilot. No new permission, upload or readiness flag."""
from collections import Counter, defaultdict
from uuid import UUID

from ..academic_reading import digest, ensure


def header(item, state, job, generation):
    stats = job.stats
    size = item["kw"]
    ensure(state.job_id == job.pk and state.generation_id == generation.pk
           and state.source_type == stats["source_type"] == "edition"
           and str(state.source_id) == item["edition"] == stats["source_id"]
           and str(state.document_revision_id) == item["rev"]
           and state.source_revision == item["revision"] == stats["source_revision"]
           and state.indexed_access_status == item["access"]
           and job.job_type == "discovery_index" and job.status == "succeeded"
           and stats["action"] == "source" and stats["generation_id"] == str(generation.pk)
           and stats["projection_version"] == 2 and UUID(stats["structure_id"])
           and not state.error and state.indexed_at and state.coverage_verified_at and
           size == item["vec"] == stats["documents"] == state.keyword_count ==
           state.vector_count == state.expected_count == state.completed_count > 0, "state_not_current")
    source = {k:item[k] for k in ("work","edition","asset","rev","revision","access","scope")}
    return dict(source=source, text_hash=state.indexed_text_checksum, publication=str(state.catalog_revision_id),
                structure=stats["structure_id"], layout="logical-node-v2", generation=str(generation.pk),
                job=str(job.pk), expected=size, model=generation.config_snapshot["embedding_artifact"],
                document=digest(["edition-document-v1",source["edition"],source["asset"],source["rev"]]))


def role(ready, vector, layout, structure, version, span, expected):
    """An unfinished current window cannot be excused by overlapping text."""
    if layout == "logical-node-v2" and structure == expected and version == 1 and not span:
        ensure(ready is True and vector is True, "missing_current_index")
        return "current"
    ensure(ready is False and vector is False and layout is None and structure is None and version is None
           and bool(span), "ambiguous_layout")
    return "legacy"


def uncovered(text, start, end, overlaps):
    ensure(0 <= start < end <= len(text), "invalid_old_range")
    cursor = start
    uncovered_ranges = []
    for a,b in sorted(overlaps):
        ensure(0 <= a < b <= len(text), "invalid_new_range")
        if b <= cursor or a >= end:
            continue
        if cursor < a:
            uncovered_ranges.append([cursor,a])
        cursor = max(cursor,b)
    if cursor < end:
        uncovered_ranges.append([cursor,end])
    return uncovered_ranges


def assemble(info, book, entries, older, check, *, batch_size=128):
    """Retain every verified anchor, even when adjacent windows overlap or text repeats."""
    source = info["source"]
    ensure(type(batch_size) is int and 1 <= batch_size <= 128 and
           all(book.source[k] == v for k,v in source.items()) and book.source["text_hash"] == info["text_hash"],
           "different_book")
    ensure(len(entries) == info["expected"] and len(entries) == len({v[0] for v in entries}) and
           not {v[0] for v in entries}.intersection(v["id"] for v in older), "incomplete_bundle")
    ordered = sorted(entries, key=lambda row:(row[1],row[2],row[3],row[0]))
    groups = []
    pages = defaultdict(list)
    stats = Counter(current=len(entries),legacy=len(older),legacy_editions=int(bool(older)))
    for i in range(0,len(ordered),batch_size):
        check()
        part = ordered[i:i+batch_size]
        for document,n,a,b,anchor,text_hash,input_hash in part:
            ensure(type(n) is int and 1 <= n <= len(book.pages) and anchor and input_hash and
                   0 <= a < b <= len(book.pages[n-1].text) and
                   digest(book.pages[n-1].text[a:b]) == text_hash, "unbound_window")
            pages[n].append((a,b))
        groups.append(dict(id=digest([info,part]),rows=part))
    stats["batches"] = len(groups)
    report = []
    for old in older:
        n,a,b = old["position"]
        ensure(0 < n <= len(book.pages), "legacy_page")
        body = book.pages[n-1].text
        gaps = uncovered(body,a,b,pages[n])
        ensure(digest(body[a:b]) == old["checksum"], "legacy_changed")
        stats["old_with_timestamp"] += bool(old["indexed"])
        stats["exact_overlap"] += not gaps
        stats["spaces"] += sum(sum(c.isspace() for c in body[x:y]) for x,y in gaps)
        stats["missing_text"] += sum(sum(not c.isspace() for c in body[x:y]) for x,y in gaps)
        report.append(dict(old,gaps=gaps))
    # A second, independent check on the exact window set to be transferred.
    for p in book.pages:
        if p.number%32 == 1:
            check()
        if p.text:
            for x,y in uncovered(p.text,0,len(p.text),pages[p.number]):
                stats["uncovered"] += sum(not c.isspace() for c in p.text[x:y])
                stats["uncovered_whitespace"] += sum(c.isspace() for c in p.text[x:y])
    return dict(info=info, groups=groups, historical=report, counts=dict(stats), state="local_plan",
                source_complete=not (stats["missing_text"] or stats["uncovered"]), upload_authorized=False)


def read_batch(plan, current, allowed, number, verify, check):
    """Yield no content until all IDs and locators in the requested batch rebind to live sources."""
    check()
    info = plan["info"]
    ensure(info == current() and allowed(info["source"]) and plan["state"] == "local_plan" and
           plan["source_complete"] and type(number) is int and 0 <= number < len(plan["groups"]),
           "recheck_scope")
    part = plan["groups"][number]
    ensure(0 < len(part["rows"]) <= 128 and part["id"] == digest([info,part["rows"]]), "changed_batch")
    actual = verify(part["rows"])
    check()
    ensure(info == current() and allowed(info["source"]) and actual == part["rows"], "changed_readback")
    return part["id"], actual
