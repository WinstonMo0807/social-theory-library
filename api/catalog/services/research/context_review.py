"""Check an existing proposition against ALL original clauses when unconstrained generation failed.

This is not a substitute for an exhaustive reading. The new response may reject
the proposed meaning. The previous speaker, role labels and selection are hidden.
"""
from ..academic_reading import digest,ensure
from ..retrieval import ordered_review as review
from . import context_retry as retry

VERSION = "neighbour-claim-check-1"
STATUS = "context-claims.status.jsonl"


def prepare(book,rows,record,entry,old,recovery,fetch,*,withdrawn=()):
    ensure(recovery["state"]=="incomplete" and recovery["failure"] not in withdrawn, "not_twice_incomplete")
    retry.reopen(book,rows,record,old,recovery,fetch,withdrawn=withdrawn)
    original,_ = retry.rr.prepare(book,rows,record,withdrawn=withdrawn)
    unit = entry["unit"]
    uid = unit["id"]
    ensure(unit["edition"]==book.source["edition"] and not unit.get("owner") and
           not any(unit[k] for k in ("retrieval_eligible","publication_eligible","speaker_verified")),
           "not_private_draft")
    model = record["source"]["model"]
    normal,codes,parts = review.prepare(book,record,entry,model)
    full = original[2]
    ensure(normal[2]["正文"]==full["原文"] and uid not in withdrawn and normal[2]["待查说法"].strip(),
           "different_focus")
    origin = [VERSION,record["id"],uid,old["input"],old["failure"],recovery["input"],recovery["failure"]]
    req,roles = review.schedule(book,model,origin,entry["unit"]["statement"],full["原文"],
                                full["前文"],full["后文"])
    ensure(req[0] not in withdrawn and req[1]==normal[1] and req[3:]==normal[3:] and roles==codes
           and req[2]==dict(normal[2],前文=full["前文"],后文=full["后文"]),"different_review")
    ensure(all(ref["id"] not in withdrawn for _,ref,_ in parts.values()),"inactive_clause")
    return req,roles,parts


def bind(book,rows,record,entry,old,recovery,fetch,answer,*,withdrawn=()):
    req,codes,parts = prepare(book,rows,record,entry,old,recovery,fetch,withdrawn=withdrawn)
    model = record["source"]["model"]
    decoded = review.decode(req,codes,model,answer)
    ensure(decoded["roles"].keys()==parts.keys(),"missing_part")
    held = {p["ref"]["id"]:p["role"] for p in entry["selected"]}
    ensure(len(held)==len(entry["selected"]),"duplicate_choice")
    output = []
    deps = retry.rr.sources(book,record) | {old["input"],old["failure"],recovery["input"],
            recovery["failure"],req[0],digest(answer),*old["added"].values()}
    for code,(_,ref,parent) in parts.items():
        book.verify(ref)
        deps.add(ref["id"])
        output.append(dict(ref=ref,parent=parent["id"],role=decoded["roles"][code],
                           prior=held.get(ref["id"]),speaker=code==decoded["speaker"],
                           scope=code==decoded["scope"]))
    ensure(held.keys()<={p["ref"]["id"] for p in output}, "missing_choice")
    # Keep the same warnings as ordered_review, while retaining this request's full context and ID.
    flags = set()
    for item in output:
        role,prior = item["role"],item["prior"]
        if prior and prior!=role:
            flags.add("changed_role")
        if role in {"qualifies","opposes","revises","exception"} and prior!=role:
            flags.add("new_restriction")
        if role=="supports" and not prior:
            flags.add("new_basis")
    if not any(p["role"]=="supports" for p in output):
        flags.add("no_direct_basis")
    if decoded["grade"]!=review.GRADES[0]:
        flags.add("check_meaning")
    elif "no_direct_basis" in flags or any(p["role"]=="opposes" for p in output):
        flags.add("inconsistent")
    if decoded["voice"]!="未明" and decoded["speaker"]=="无":
        flags.add("voice_unanchored")
    if decoded["voice"]!=entry["unit"]["suggested_voice"]:
        flags.add("changed_voice")
    if decoded["stance"]!=entry["unit"]["stance"]:
        flags.add("changed_stance")
    if decoded["scope"]=="无" and entry["unit"]["scope"].strip():
        flags.add("scope_not_found")
    if decoded["scope"]!="无" and not entry["unit"]["scope"].strip():
        flags.add("scope_to_read")
    value = dict(protocol=VERSION,state="machine_recheck",approval="unreviewed",model=model,
                 record=record["id"],unit=entry["unit"]["id"],input=req[0],response=digest(answer),
                 speaker_verified=False,publication_eligible=False,retrieval_eligible=False,
                 grade=decoded["grade"],suggested_voice=decoded["voice"],stance=decoded["stance"],
                 clauses=output,flags=sorted(flags),dependencies=sorted(deps))
    identity = digest(value)
    ensure(identity not in withdrawn and deps.isdisjoint(withdrawn),"withdrawn")
    return dict(value,id=identity)


def result(book,rows,record,entry,old,recovery,fetch,binding,*,withdrawn=()):
    req,_,_ = prepare(book,rows,record,entry,old,recovery,fetch,withdrawn=withdrawn)
    handle = req[0]
    ensure(binding["input"]==handle,"different_review")
    if binding["state"]=="pending":
        ensure(binding==dict(input=handle,state="pending"),"unexpected_result")
        return None
    if binding["state"]=="incomplete":
        marker = dict(input=handle,state="incomplete",version=VERSION)
        failure = digest(marker)
        ensure(failure not in withdrawn and binding==dict(input=handle,state="incomplete",failure=failure)
               and fetch(failure)==marker,"unverified_failure")
        return None
    ensure(binding["state"]=="reviewed","unknown_review")
    answer = fetch(handle,binding["response"])
    data = bind(book,rows,record,entry,old,recovery,fetch,answer,withdrawn=withdrawn)
    ensure(binding==dict(state="reviewed",input=handle,response=digest(answer),check=data["id"]),
           "different_review")
    return data
