"""One longer reply for a failed adjacent-context reading, with separate provenance."""
from ..academic_reading import digest, ensure
from . import context_reread as rr

VERSION = "context-retry-1"
STATUS = "context-retry.status.jsonl"
LIMIT = 1200


def receipt(first):
    return dict(version=rr.VERSION, input=first, issue="incomplete")


def prepare(book, rows, record, original, fetch, *, withdrawn=()):
    """Rebuild exactly the same messages and selectable clauses. Only increase the reply ceiling."""
    ensure(original["state"]=="incomplete", "not_incomplete")
    failed = original["failure"]
    ensure(failed==digest(receipt(original["input"])) and failed not in withdrawn, "inactive_failure")
    rr.reopen(book,rows,record,original,fetch,withdrawn=withdrawn)
    first, additions = rr.prepare(book,rows,record,withdrawn=withdrawn)
    handle,prompt,body,shape,limit = first
    ensure(limit<LIMIT, "limit_exhausted")
    request = rr.oc.cr.rv.call(book,record["source"]["model"],[VERSION,handle,failed,record["id"]],
                               prompt,body,shape,LIMIT)
    ensure(request[0]!=handle and request[0] not in withdrawn, "inactive_retry")
    return request, additions


def bind(book, rows, record, original, answer, fetch, *, withdrawn=()):
    """Validate the actual retry receipt. Never adapt a reply to fit the old input hash."""
    request,added = prepare(book,rows,record,original,fetch,withdrawn=withdrawn)
    oc = rr.oc
    old = record["source"]
    raw = oc.cr.rv.reply(request,old["model"],answer)
    ensure(type(raw) is dict and raw.keys()=={"判断","待查"} and type(raw["判断"]) is list
           and oc._text(raw["待查"],80), "wrong_reply")
    source = dict(old,protocol=VERSION,input=request[0],response=digest(answer),original_record=record["id"],
                  original_input=old["input"],retry_of=original["input"],failure=original["failure"],
                  output_limit=LIMIT)
    focus = rows[record["start"]:record["stop"]]
    labels = {v["id"]:v["label"] for v in record["coverage"]}
    signals = {v.proof["id"]:v for v in focus}
    _,parts = oc.clauses.sections(book,focus)
    rules = request[3]["properties"]["判断"]["items"]["properties"]
    entries,holds,seen = [],[],set()
    deps = rr.sources(book,record) | {original["input"],original["failure"],request[0],source["response"]}
    deps.update(v["id"] for v in added.values())
    for n,item in enumerate(raw["判断"]):
        uid = digest(item)
        try:
            ensure(uid not in seen,"repeated")
            seen.add(uid)
            unit,selected = oc._unit(book,item,rules,parts,labels,record["context"],source,n,signals)
        except ValueError as exc:
            if str(exc) not in {"fields","codes","category","text","same_clause","missing_basis","repeated"}:
                raise
            holds.append([n,str(exc)])
            continue
        entries.append(dict(unit=unit,selected=selected))
        deps.add(unit["id"])
        deps.update(p["ref"]["id"] for p in selected)
    result = dict(source=source,added=added,entries=entries,holds=holds,check=raw["待查"],
                  differences=list(rr.differences(record["entries"],entries)),dependencies=sorted(deps))
    stamp = digest(result)
    ensure(stamp not in withdrawn and deps.isdisjoint(withdrawn),"withdrawn")
    return dict(result,id=stamp)


def failure(handle):
    return dict(version=VERSION,input=handle,issue="incomplete")


def identity(original,request):
    return dict(record=original["record"],first=original["input"],failure_of_first=original["failure"],
                input=request[0],added=original["added"])


def reopen(book,rows,record,original,row,fetch,*,withdrawn=()):
    request,_ = prepare(book,rows,record,original,fetch,withdrawn=withdrawn)
    expected = identity(original,request)
    ensure(all(row[k]==v for k,v in expected.items()),"wrong_retry")
    if row["state"]=="pending":
        ensure(row==dict(expected,state="pending"),"unexpected_result")
        return None
    if row["state"]=="incomplete":
        marker = failure(request[0])
        fid = digest(marker)
        ensure(fid not in withdrawn and row==dict(expected,state="incomplete",failure=fid)
               and fetch(fid)==marker,"unverified_failure")
        return None
    ensure(row["state"]=="compared","unknown_state")
    answer = fetch(request[0],row["response"])
    result = bind(book,rows,record,original,answer,fetch,withdrawn=withdrawn)
    ensure(row==dict(expected,state="compared",comparison=result["id"],response=digest(answer)),
           "wrong_retry_result")
    return result
