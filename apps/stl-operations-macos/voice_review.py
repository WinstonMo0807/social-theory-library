"""Private first readings. Reveal a machine draft only after that reader has recorded a decision."""
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path

from catalog.models import Work
from catalog.services.academic_reading import authorized_volume, digest, ensure
from catalog.services.retrieval import source_reading as sr
from catalog.services.retrieval import speech_links
from catalog.services.retrieval import speaker_choice as choice
from catalog.services.academic_links import vocabulary, MentionIndex
from compilation_status import last
import context_desk as desk


PLAN = "2a1bf6fcfe6c1b38022773fc5cdb758f02b42f718bd993234d9b28ac7ce2463d"
PAIRED = "9f48ef0e0ff4cbe96d457ce13cdb515b34b2024968be09d0a85d2715457e248d"
REPORT = "3978bde89384aced56b39cbd03b2aebefa68d8953a5acfc72d487183dbf3769c"
NAMED = ("a8f73fd533dea12517375a00a8fcbcdbf1ced6378b31765ca56ccac0a4aee6be",
         "79f11f66c11828f027ce2711e49ff9d67d71e367a0a909551b447dccd4189634")
LABELS = ("voice", "mode", "polarity", "attitude")
CHECKS = {
    "nested_or_self_report":"区分作者自述、回顾旧说和转述他人。",
    "speaker_mismatch":"发言身份和表述方式可能不相符。",
    "possible_report":"原文可能在转述，请检查前后发言者。",
    "quotation_boundary":"核对引语起止及引号内是否只是术语。",
    "recheck_negation":"原文有否定字样，请检查它否定的对象。",
    "possible_limit":"这句话可能有限定，草稿未选片段。",
    "check_limits":"草稿缺少范围，请回读前后段，核对判断的适用条件。",
    "unclear_limit":"限定片段和限定类型未能相互印证。",
    "incomplete_exemplar":"补读研究困难、材料、分析操作及其条件。",
}


def decision(key, data, available, people, plan=PLAN):
    ensure(type(data) is dict and set(data) == {"id","seconds","limit","page","speaker",*LABELS}
           and data["id"] == key and data["page"] is True, "incomplete_decision")
    ensure(all(data[k] in sr.FIELDS[k] for k in LABELS)
           and data["speaker"] in ("0","unresolved",*people)
           and type(data["limit"]) is int and data["limit"] in available, "unknown_option")
    seconds = data["seconds"]
    ensure(type(seconds) in (int, float) and isfinite(seconds) and 0 < seconds < 86400, "invalid_time")
    return dict(data, plan=plan, adjudicated=False, state="individual")


def record_first(path, value):
    """Concurrent windows must not replace an earlier independent judgment."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        ensure(last(path) == value, "already_recorded")
        return
    with os.fdopen(fd, "w") as f:
        print(json.dumps(value), file=f, flush=True)
        os.fsync(f.fileno())


def progress(visible, actor, plan=PLAN):
    """Only read this person's receipts for the still-authorized sample. No model reads."""
    ids, done = [], set()
    for number, (_, sample) in enumerate(visible):
        uid = digest([plan, sample, str(actor)])
        ids.append(uid)
        path = desk.BASE/("voice-first-"+uid+".jsonl")
        item = last(path)
        if item:
            ensure(item.get("id")==uid and item.get("plan")==plan and item.get("state")=="individual"
                   and item.get("adjudicated") is False and item.get("page") is True, "wrong_receipt")
            done.add(number)
    return ids, done


def next_position(total, done, current):
    return next((n % total for n in range(current+1,current+total+1) if n % total not in done), None)


def verify_result(index, book, proof, packet, people, key, *, named=False):
    """Rebind a private model result. The bridge never returns this directly."""
    plan_key, report_key = NAMED if named else (PLAN,REPORT)
    report = desk.artifact(report_key)
    ensure(report["plan"] == plan_key and report["publication_eligible"] is False and
           report["retrieval_eligible"] is False, "unexpected_report")
    if index >= len(report["samples"]):
        return None
    record = desk.artifact(report["samples"][index])
    ensure(record["proof"] == proof and record["plan"] == plan_key and record["input"] == key
           and record["edition"] == book.source["edition"] and record["submitted"] is False, "wrong_sample")
    # Reply keys identify the request. Check the content hash separately.
    raw = desk.artifact(key, record["reply"])
    plan = desk.artifact(plan_key)
    linked = speech_links.bind(book,proof,packet,raw,plan["model"],key,people)
    result = linked["output"]
    ensure(result == record["output"], "changed_projection")
    if named:
        ensure(plan["code"]==sha256(Path(speech_links.__file__).read_bytes()).hexdigest()
               and record["links"]==linked["records"],"changed_speech_links")
    return describe(book,raw,linked,packet)


def describe(book,raw,linked,packet):
    result=linked["output"]
    fragments=[]
    for row in speech_links.reviews(book,linked):
        excerpt = {label:book.verify(linked["proofs"][ref])[0] for label,ref in row["spans"].items()}
        fragments.append(dict(speaker=excerpt["speaker"],verb=excerpt["reporting"],
                              focus=excerpt["proposition"],negative=excerpt.get("negative"),
                              reaction=excerpt.get("reaction"),disputed=bool(row["flags"]),
                              comparison=row["comparison"]))
    issues=[label for flag,label in CHECKS.items() if flag in result["flags"]]
    if raw["speaker"]=="0" and raw["voice"] in ("被引学者","受访者"):
        issues.append("模型未选姓名。原句出现的人可能只是讨论对象。" if packet["people"] else
                      "原句没有可供模型选择的姓名。请核对原页、上下文或词表缺项。")
    return raw, fragments, issues


def compare(index, book, proof, packet, people, key, saved, *, named=False):
    if not REPORT or not saved:
        return None
    checked = verify_result(index, book, proof, packet, people, key, named=named)
    if checked is None:
        return None
    return difference(checked,packet,saved)


def difference(checked,packet,saved):
    raw, fragments, issues = checked
    return dict(labels={k:raw[k] for k in LABELS}, limit=raw["limit"], statement=raw["statement"],
                speaker=packet["people"].get(raw["speaker"],"未选姓名"), kind=raw["kind"],
                fragments=fragments, issues=issues,
                differences=[k for k in (*LABELS,"speaker","limit") if raw[k] != saved[k]])


def check_arm(plan,sample,arm,book,proof,packet,shape,people):
    """Replay exactly the reply bound to the original prompt, representation and proof."""
    key=choice.call_key(packet,shape,arm,plan["model"],proof["id"])
    record=desk.artifact(sample["arms"][arm])
    ensure(record["input"]==key and record["plan"]==plan["trial"] and record["arm"]==arm
           and record["position"]==sample["position"] and record["submitted"] is False,"wrong_arm")
    raw=desk.artifact(key,record["reply"])
    canonical=choice.decode(packet,shape,arm,raw)
    ensure(canonical==record["canonical"],"altered_name")
    profile=dict(plan["model"],arm=arm,wire=key)
    linked=speech_links.bind(book,proof,packet,canonical,profile,record["bound"],people)
    ensure(record["projection"]==linked,"altered_reading")
    return describe(book,canonical,linked,packet)


def both_readings(plan,sample,book,proof,packet,shape,people,prior):
    if not prior:
        return None,None
    return tuple(difference(check_arm(plan,sample,arm,book,proof,packet,shape,people),packet,prior)
                 for arm in choice.ARMS)


def shared_basis(manifest,allowed,index,sample,book,check):
    """Called only after BOTH replays in both_readings. Never expose other cases or prior opinions."""
    ed=sample["edition"]
    keys={key for key,_,_ in sample["row"][3] if index.entries[key]["kind"]=="person"}
    notes,rows=desk.report_notes(manifest,{ed:allowed[ed]},index,keys,check)
    row=rows.get(sample["position"])
    if row is None:
        return None
    p=row[-1]
    tasks=[]
    for arm in choice.ARMS:
        record=desk.artifact(sample["arms"][arm])
        task=notes.review(book,p,record["projection"])
        if task:
            tasks.append(task)
    graph,view=notes.view()
    block=view[p["id"]]["block"]
    ensure(set(tasks)=={n["id"] for n in graph.backlinks(block) if n["kind"]=="report_review"}
           and len(tasks)==len(set(tasks)),"unbound_review")
    return dict(drafts=len(tasks),block=block,fields=view[p["id"]]["fields"])


def open_sample(user, request, *, monitor=None):
    desk.access(user)
    check = monitor or desk.guard()
    check(True)
    named = request.get("named",False)
    paired = request.get("paired",False)
    ensure(type(named) is bool and type(paired) is bool and not (named and paired),"invalid_selection")
    plan_key = PAIRED if paired else NAMED[0] if named else PLAN
    plan = desk.artifact(plan_key)
    manifest = desk.artifact(desk.MANIFEST)
    ensure(plan["guide"] == desk.MANIFEST and plan["scope"] == manifest["scope"]
           and plan["rules"] == sha256(Path(sr.__file__).read_bytes()).hexdigest()
           and plan["automatic_promotion"] is False, "stale_plan")
    if paired:
        ensure(plan["model"]["code"][1]==sha256(Path(choice.__file__).read_bytes()).hexdigest()
               and plan["links"]==sha256(Path(speech_links.__file__).read_bytes()).hexdigest()
               and plan["index"]==desk.PERSON_INDEX,"changed_protocol")
    _, statuses, allowed = desk.authorized(user, manifest, [])
    visible = [(i, row) for i, row in enumerate(plan["samples"]) if row["edition"] in allowed]
    ids, done = progress(visible, user.pk,plan_key)
    position = request.get("index", next_position(len(ids),done,-1) or 0)
    ensure(type(position) is int and 0 <= position < len(visible), "invalid_index")
    index, sample = visible[position]
    ed = sample["edition"]
    book = authorized_volume(allowed[ed], statuses, check, raw_only=True)
    page = book.pages[sample["page"]-1]
    ensure((page.key, page.checksum) == (sample["uid"], sample["checksum"]), "stale_page")
    works = {r["work"] for r in manifest["books"].values()}
    terms = MentionIndex(vocabulary(works))
    ensure(terms.fingerprint == manifest["lexicon"], "lexicon_changed")
    people = [e["term"] for e in terms.entries.values() if e["kind"] == "person"]
    desk.ctx.verify_row(page.text, sample["row"], terms.entries)
    a,b = sample["row"][:2]
    proof = book.evidence([(page.number,a,b)])
    packet, shape = sr.prepare(book,proof,people)
    key = digest([sr.VERSION,plan["model"],proof["id"],sr.INSTRUCTION,packet,shape])
    uid = ids[position]
    name = "voice-first-"+uid+".jsonl"
    prior = last(desk.BASE/name)
    available = [-1,*shape["properties"]["limit"]["enum"]]
    if prior:
        ensure(prior.get("plan") == plan_key and prior.get("state") == "individual"
               and prior.get("adjudicated") is False, "bad_receipt")
        prior = decision(uid, {k:prior[k] for k in ("id","seconds","limit","page","speaker",*LABELS)},
                         available, packet["people"],plan_key)
    if "decision" in request:
        value = decision(uid,request["decision"],available,packet["people"],plan_key)
        ensure(not prior or prior == value, "first_read_already_recorded")
        if not prior:
            check(True)
            desk.access(user)
            ensure(desk.authorized(user,manifest,[])[2] == allowed and
                   MentionIndex(vocabulary(works)).fingerprint == manifest["lexicon"], "changed_access")
            record_first(desk.BASE/name,value)
            prior = value
    if prior:
        done.add(position)
    basis=None
    if paired:
        model,alternative=both_readings(plan,sample,book,proof,packet,shape,people,prior)
        if prior:
            basis=shared_basis(manifest,allowed,terms,sample,book,check)
    else:
        model=compare(index,book,proof,packet,people,key,prior,named=named)
        alternative=None
    target = desk.page_only(user,allowed[ed],desk.RevisionPage.objects.get(pk=page.key),a,b)
    title = Work.objects.values_list("title",flat=True).get(pk=allowed[ed]["work"])
    check(True)
    desk.access(user)
    ensure(desk.authorized(user,manifest,[])[2] == allowed and
           MentionIndex(vocabulary(works)).fingerprint == manifest["lexicon"], "lost_access")
    return dict(id=uid, title=title, index=position, total=len(visible), pageTarget=target,
                before=packet["before"], exact=page.text[a:b], after=packet["after"],
                choices={k:list(sr.FIELDS[k]) for k in LABELS}, people=packet["people"],
                fragments=[dict(number=k,text=t) for k,t in packet["focus"] if k in available],
                saved=bool(prior), recorded=len(done), pending=next_position(len(ids),done,position),
                labels={k:prior[k] for k in (*LABELS,"speaker")} if prior else {},
                limit=prior["limit"] if prior else None, model=model, alternative=alternative,basis=basis)
