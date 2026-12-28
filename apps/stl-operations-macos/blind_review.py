"""Private first readings only. Never expose an engine or treat one reader as adjudication."""
from hashlib import sha256
import fcntl
import json
from math import isfinite

from catalog.services.discovery_sources import edition_scope_records
from catalog.services.knowledge_sources import digest
from catalog.services.retrieval.locators import current_source_locators
from catalog.services.retrieval.research_review import citation
from common.capabilities import Capability, has_capability
from reading.research import access_for, citation_reader
from compilation_status import append, last, verify_directory
from weknora_control import ROOT, private

BASE = ROOT / "d2-20261225"
PLAN = "a4bda37d86439b3ef1262c785d210cc259d3bc918d672f08bcb3008ca19c003d"
MASKED = "31343da495422ba6b48d747c1bdb72f309772ea642fb37885b2cb5f6dc88d1d8"
PAIRED = "d55fa0ee54fa57f1754de5ca40e6f8e26dfbcf1bd686c4fa0fbabd1a05937bdd"
THIRD = "c2c75b5bd152af66e3b2bee43bb23160355b2bbef7d39dd065475ff3a504026f"
TERMS = "de453b8342896e39b3ac869014cbc45cd7496869e5b88a6f0a4489c09a17afaa"
ROLES = ("unrelated", "context", "qualifies", "counter", "direct")
CHECKS = ("page_checked","quote_checked","attribution_checked","conditions_checked")
RETURN = "c571e5ef69b5fe3cbac7dbf2dae8ebd782d01d7c55d2f049e0e62fde6c29d2c7"
COMPARISON = "8d0eb8482d94b4fe9445f1049d470f96dea4bbb5be752a2d4f1c08587f97cfba"
OUTLINE = "6976451510346787d168338ea7940f9a9f26e430d570167679b14cd88b0c553f"
ROUTE_CHAPTER = "b2bae238b4fcbad144221fe508f1a6cd0b20d1a7e03d6f513bb7cf836bbf3d85"
ROUTE_EXCERPT = "86919d065b2e3b2df4e5c352ca962418f6f8c8c523ae350aba7dc7ed91ed20f6"
SCHOLAR = "007575cb8fd074f9f76093f24c749e38b710e798ccfed6caa64bab6053c11a13"
SCHOLAR_OUTSIDE = "b9d612f5e7852fa0c5a657e125cc9d4d1c105fda1adcdb152496737739a099b1"
SCHOLAR_CURRENT = "771ce1a53bfc76c9e82cb7196b40db26b2226bfde29c5da6d57742cf69805707"
SCHOLAR_CURRENT_OUTSIDE = "615d1e142700e460078c0cdad24b58a7b78b5772b1be5d5e65e56de14e9b6432"
SCHOLAR_COMPLEMENT = "6b388fce2b34a871ea6ebdd25d18b68ec7a025ebcfe547c5e17e737d5cb0b6e2"
SCHOLAR_READING = "7d8c689a78ba21c8783b9e339e2303adc2eb26b7f31bd00b125eb2a2aa3b5dcd"
SCHOLAR_PAIRED = "543f893d1d3d12b750f5645edadc060ce0ad639053159e856edb07108020e11d"
SCHOLAR_PAIRED_OUTSIDE = "886eb702d6efec19270282167dafb5b76c0d1559fc693a7c620016286f17fb96"
SCHOLAR_PAIRED_READING = "1f85ae5d0df71e6e26828db548afab7d382881d251eff12f90fd7e0c98572429"
SCHOLAR_THEORY = "b10439855051c3930d48b65efe03fd332d642b350420f5fd6e6090ed8ec7b3f2"
SCHOLAR_THEORY_OUTSIDE = "0cb1c19c474085b56e37e0f6b7da260e14199c057f69a984ae56ae8d678f96dc"
SCHOLAR_THEORY_READING = "cba739cabfaaa5b7bee9a3a3dd28a1cb974eb266e9d0f4f989368e07ec0d8d06"
PROMPTS = "9589d1b3127e894c11a7bb868014926d3147194b83620342b2ffa44934c1ca40"


def require(ok):
    if not ok:
        raise ValueError("invalid or changed review input")


def read(filename, expected):
    path = BASE / filename
    require(private(path) and path.is_file() and not path.stat().st_mode & 0o077 and path.stat().st_size<=6_000_000)
    raw = path.read_bytes()
    require(sha256(raw).hexdigest()==expected)
    return json.loads(raw)


def load_queue():
    verify_directory(BASE)
    study = read("study-v1.json", PLAN)
    questions = read("questions-v1.json", study["questions"])
    items = read("masked-four-v1.json", MASKED)
    require(len(items)==len(questions)==40 and {q["question"] for q in items}==set(questions))
    return [(questions[q["question"]], c) for q in items for c in q["candidates"]]


# The fifth study has no packet digests until both shards are sealed. Bind
# the approved inputs here, then follow the local scheduler's verified receipts.
FIFTH = {"scholar_inquiry":"desk","scholar_inquiry_outside":"outside","scholar_inquiry_reading":"reading"}
FIFTH_PLAN = "cb5a66146093322da51f2291b040078ad5ecd8d2dc74b55b3cc8e6469a9090c8"
FIFTH_BINDING = "c4af069b83546514df7b59489b46512713dbf90762d06f2bae1f455d2415086e"
FIFTH_COMPANION = "fd23cc62897a0869a542aae16ec0b79b31044a989e1e3468654b93f5aa1ea0f5"


def fifth_packet(study):
    from context_desk import artifact
    root = BASE/"scholar-trial-5"
    verify_directory(BASE/"scheduled-fifth")
    state = last(BASE/"scheduled-fifth/progress.json")
    require(state.get("phase") in ("read","recover","review","finished") and not state.get("hold"))
    verify_directory(root)
    plan = read(root/"plan.json",FIFTH_PLAN)
    results = [state["first"],state["second"]]
    questions = set()
    for n,stamp in enumerate(results,1):
        verify_directory(root/str(n))
        shard = read(root/str(n)/"results.json",stamp)
        seal = read(root/str(n)/"seal.json",shard["seal"])
        require(seal == dict(plan=FIFTH_PLAN,binding=FIFTH_BINDING,number=n,code=plan["code"],
                             identity=plan["identity"],questions=plan["batches"][n-1])
                and len(shard["entries"])==24 and questions.isdisjoint(shard["entries"]))
        questions.update(shard["entries"])
    report = read(root/"exposure.json",state["exposure"])
    comparison = read(root/"comparison.json",state["comparison"])
    require(report["plan"]==comparison["plan"]==FIFTH_PLAN and
            report["binding"]==comparison["binding"]==FIFTH_BINDING and
            comparison["companion"]==FIFTH_COMPANION and comparison["details"].keys()==questions and
            report["results"]==comparison["results"]==results and
            report["academic_scores"] is comparison["academic_scores"] is None and
            comparison["publication"] is False)
    receipt = artifact(state["receipt"])
    require(receipt["origin"]==state["comparison"] and receipt["exposure"]==state["exposure"] and
            receipt["packet"]==state["packet"] and receipt["pilot"] is False and
            receipt["publication"] is False and receipt["academic_scores"] is None)
    requirements = read(root/"requirements-review.json",state["requirements"])
    require(requirements["review"]==report["review"] and requirements["questions"].keys()==questions)
    kind = FIFTH[study]
    if kind=="reading":
        return root/("reading-"+state["comparison"]+".json"),state["packet"],questions
    return root/(kind+".json"),report[kind],questions


def select_queue(study, statuses, *, groups=None):
    if study == "original":
        return MASKED, load_queue(), {}
    studies = {"theory": ("paired-review-1.json", PAIRED, 24),
               "third": ("paired-review-3.json", THIRD, 12),
               "return": ("paired-review-return-1.json", RETURN, 24),
               "comparison": ("paired-review-comparison-1.json", COMPARISON, 24),
               "outline": ("outline-questions-1/review.json", OUTLINE, 24),
               "route_chapter": ("route-study-1/chapter/review.json", ROUTE_CHAPTER, 24),
               "route_excerpt": ("route-study-1/excerpt/review.json", ROUTE_EXCERPT, 24),
               "scholar": ("scholar-trial-1/desk.json", SCHOLAR, 48),
               "scholar_outside": ("scholar-trial-1/scholar-outside-1.json", SCHOLAR_OUTSIDE, 48),
               "scholar_current": ("scholar-trial-2/desk.json", SCHOLAR_CURRENT, 48),
               "scholar_current_outside": ("scholar-trial-2/outside.json", SCHOLAR_CURRENT_OUTSIDE, 48),
               "scholar_complement": ("scholar-trial-2/complement-4804806f84278778b590b867cc250c67ff4f01047316627dff475cd16ad57117.json",
                                       SCHOLAR_COMPLEMENT, 48),
               "scholar_reading": ("scholar-trial-2/reading-85b80acd2fe82395bffffc04e4816130b33771ac0aa2dd343294e5efc0b7cc57.json",
                                   SCHOLAR_READING, 48),
               "scholar_paired": ("scholar-trial-3/desk.json", SCHOLAR_PAIRED, 48),
               "scholar_paired_outside": ("scholar-trial-3/outside.json", SCHOLAR_PAIRED_OUTSIDE, 48),
               "scholar_paired_reading": ("scholar-trial-3/reading-02f5ba30e431efc575f59477564c874254f39e5f08192cf645e4019e09e62c0c.json",
                                          SCHOLAR_PAIRED_READING, 48),
               "scholar_theory": ("scholar-trial-4/desk.json", SCHOLAR_THEORY, 48),
               "scholar_theory_outside": ("scholar-trial-4/outside.json", SCHOLAR_THEORY_OUTSIDE, 48),
               "scholar_theory_reading": ("scholar-trial-4/reading-dbc0abf47fd4f235e6c2b8d39ac62e1111067832256da351eff833dc2617f2c8.json",
                                          SCHOLAR_THEORY_READING, 48),
               "terms": ("terms-review-1.json", TERMS, 12)}
    require(isinstance(study, str) and (study in studies or study in FIFTH))
    verify_directory(BASE)
    if study in FIFTH:
        filename, stamp, questions = fifth_packet(study)
        count = 48
    else:
        filename, stamp, count = studies[study]
    if study in ("scholar","scholar_outside"):
        verify_directory(BASE/"scholar-trial-1")
    if study in ("scholar_current","scholar_current_outside","scholar_complement","scholar_reading"):
        verify_directory(BASE/"scholar-trial-2")
    if study.startswith("scholar_paired"):
        verify_directory(BASE/"scholar-trial-3")
    if study.startswith("scholar_theory"):
        verify_directory(BASE/"scholar-trial-4")
    if study == "outline":
        verify_directory(BASE/"outline-questions-1")
    if stamp in (ROUTE_CHAPTER, ROUTE_EXCERPT):
        verify_directory(BASE/"route-study-1")
        verify_directory((BASE/filename).parent)
    packet = read(filename, stamp)
    scope, items, prompts = packet["scope"], packet["items"], packet["prompts"]
    # A generated question may itself depend on a restricted edition. Do not
    # disclose which work produced it, even to the person doing the first read.
    require(len(scope) == 58 and len(prompts) == len(items) == count and
            {item["question"] for item in items} == set(prompts))
    if study in FIFTH:
        require(prompts.keys()==questions and all(digest(["trial-2",text])==qid for qid,text in prompts.items()))
    current_scope(scope, statuses)
    if study=="comparison":
        from catalog.services.retrieval.comparison_reading import Comparison
        verify_directory(BASE/"comparison-1")
        lock = read("comparison-1/questions.lock.json",PROMPTS)
        focus = read("comparison-1/focus.json",lock["focus"])
        require(focus.keys()==prompts.keys())
        labeled = {}
        for q,v in focus.items():
            question = Comparison(v["word"],*v["questions"])
            require(question.original==prompts[q])
            labeled[q] = f"共用词形「{question.word}」\n第一问　{question.first}\n第二问　{question.second}"
        prompts = labeled
    if groups is not None:
        require(study.startswith("scholar") and not groups)
        for item in items:
            for candidate in item["candidates"]:
                require(candidate["id"] not in groups)
                groups[candidate["id"]] = item["question"]
    queue = [(prompts[q["question"]], c) for q in items for c in q["candidates"]]
    require(queue and all(scope.get(c["edition"]) == c["source_revision"] for _, c in queue))
    return stamp, queue, scope


def current_scope(scope, statuses):
    if scope:
        active = {str(k):v for k,v,_ in edition_scope_records(statuses)}
        require(all(active.get(k) == v for k,v in scope.items()))


def page_bound(candidate, statuses, *, opened=None):
    """Reuse only a volume opened under the current context request, never a saved grant."""
    from catalog.services.discovery_sources import source_queryset
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.academic_wiki import page_link
    from context_desk import guard
    ref = candidate["page_source"]
    ed = ref["edition"]
    pub = source_queryset("edition",statuses).select_related(
        "active_catalog_revision__reader_asset").get(pk=ed).active_catalog_revision
    item = {k:ref[k] for k in ("edition","work","asset","rev","revision")}
    item.update(scope=f"edition:{ed}:{ref['revision']}",access=pub.reader_asset.access_status)
    require((candidate["edition"],candidate["revision"],candidate["asset"],candidate["source_revision"])==
            (ed,ref["rev"],ref["asset"],ref["revision"]) and
            candidate["segments"]==[[s["page_number"],s["start"],s["end"]] for s in ref["segments"]])
    book = opened if opened is not None else authorized_volume(item,statuses,guard(),raw_only=True)
    require(item["access"] in statuses and all(book.source.get(k)==v for k,v in item.items()))
    pieces = book.verify(ref)
    return dict(work_id=ref["work"], exact="\n".join(pieces),
                segments=[dict(exact=text) for text in pieces], page_url=page_link(ref))


def rebound(candidate, statuses, *, opened=None):
    editions={str(k):v for k,v,_ in edition_scope_records(statuses)}
    require(editions.get(candidate["edition"])==candidate["source_revision"])
    if "page_source" in candidate:
        return page_bound(candidate, statuses, opened=opened)
    key=candidate["anchor"]
    loc=current_source_locators([{"anchor_id":key}],statuses).get(key)
    require(loc and (loc["asset_id"],loc["edition_id"],loc["document_revision_id"],loc["content_hash"])==
            (candidate["asset"],candidate["edition"],candidate["revision"],candidate["checksum"]))
    require(candidate["segments"]==[[s["page_number"],s["start"],s["end"]] for s in loc["segments"]]
            and candidate["segment_hashes"]==[s["content_hash"] for s in loc["segments"]])
    return loc


def review_fields(stamp):
    return ("id","seconds","first","second") if stamp==COMPARISON else ("id","seconds","role",*CHECKS)


def decision(candidate, data, stamp=MASKED, *, by_question=False):
    require(isinstance(data,dict))
    fields = set(review_fields(stamp))
    if "measuredMs" in data:
        require(by_question)
        fields.add("measuredMs")
    require(set(data)==fields and data["id"]==candidate["id"])
    seconds=data["seconds"]
    require(type(seconds) in (int,float) and isfinite(seconds) and 0<seconds<86400)
    if "measuredMs" in data:
        ms = data["measuredMs"]
        require(type(ms) is int and 0 < ms <= int(seconds*1000))
    sides = [data["first"],data["second"]] if stamp==COMPARISON else [data]
    for v in sides:
        require(type(v) is dict and (stamp!=COMPARISON or set(v)=={"role",*CHECKS}) and
                v["role"] in ROLES and all(type(v[k]) is bool for k in CHECKS))
        require(v["role"]!="direct" or all(v[k] for k in CHECKS))
    return dict(data,state="individual",adjudicated=False,study=stamp)


def progress(path, stamp, by_id, *, latest=None):
    """Read only the current user's private receipt file. Never count skips or duplicates."""
    require(not path.is_symlink())
    if not path.exists():
        return set()
    require(path.is_file() and private(path) and not path.stat().st_mode & 0o077)
    done = set()
    with path.open("rb") as f:
        fcntl.flock(f,fcntl.LOCK_SH)
        for line in f:
            row = json.loads(line)
            require(row["study"]==stamp and row["state"]=="individual" and
                    row["adjudicated"] is False and row["id"] in by_id)
            fields = {k:row[k] for k in review_fields(stamp)}
            if "measuredMs" in row:
                fields["measuredMs"] = row["measuredMs"]
            checked = decision(row,fields,stamp,by_question=True)
            if latest is not None:
                latest[row["id"]]=checked
            done.add(row["id"])
    return done


def describe_own(entry):
    labels = dict(zip(ROLES,("无关","背景或仅提及","限定","反证","直接回答"),strict=True))
    missing = [title for field,title in zip(CHECKS,("原页","原文","归属","条件"),strict=True)
               if not entry[field]]
    return labels[entry["role"]] + ("，待核" + "、".join(missing) if missing else "，四项已核")


def question_state(queue, groups, index, latest):
    """Only the current user's own initial readings in this masked question."""
    uid = queue[index][1]["id"]
    group = groups[uid]
    here = [(n,c["id"]) for n,(_,c) in enumerate(queue) if groups[c["id"]]==group]
    result = dict(total=len(here), completed=sum(k in latest for _,k in here),
                  pending=next((n for n,k in here if k not in latest and n!=index),None),
                  peers=[])
    # Only latest assessments, not a total for repeated work or unmeasured visits.
    times = [latest[k]["measuredMs"] for _,k in here if k in latest and "measuredMs" in latest[k]]
    if times:
        result.update(timed=len(times), measuredMs=sum(times))
    if uid in latest:
        result["mine"] = describe_own(latest[uid])
        result["peers"] = [dict(index=n,id=k,label=describe_own(latest[k]))
                           for n,k in here if n!=index and k in latest]
    return result


def peer_candidate(queue, groups, index, latest, selection):
    """The operator must already have assessed both excerpts independently."""
    require(type(selection) is dict and set(selection)=={"base","index","id"})
    n = selection["index"]
    require(type(n) is int and 0<=n<len(queue) and n!=index)
    primary, peer = (queue[i][1] for i in (index,n))
    one, other = primary["id"], peer["id"]
    require(selection["base"]==one and selection["id"]==other and one!=other
            and one in latest and other in latest and groups[one]==groups[other])
    return peer


def question_pages(candidates, statuses):
    """Verify only the union of the requested evidence pages within this one IPC call."""
    from catalog.services.discovery_sources import source_queryset
    from catalog.services.research.selection_readings import _read_pages
    from context_desk import guard
    targets = {}
    for candidate in candidates:
        if "page_source" not in candidate:
            continue
        ref = candidate["page_source"]
        item = {k:ref[k] for k in ("edition","work","asset","rev","revision")}
        ed = item["edition"]
        require((ed,item["rev"],item["asset"],item["revision"]) ==
                tuple(candidate[k] for k in ("edition","revision","asset","source_revision"))
                and 0<len(ref["segments"])<=100
                and candidate["segments"]==[[s["page_number"],s["start"],s["end"]] for s in ref["segments"]])
        original,numbers = targets.setdefault(ed,(item,set()))
        require(original==item)
        for segment in ref["segments"]:
            n = segment["page_number"]
            require(type(n) is int and n>0)
            numbers.add(n)
    checked = {}
    if targets:
        check = guard()
        for ed,(item,numbers) in targets.items():
            check()
            publication = source_queryset("edition",statuses).select_related(
                "active_catalog_revision__reader_asset").get(pk=ed).active_catalog_revision
            item.update(scope=f"edition:{ed}:{item['revision']}",access=publication.reader_asset.access_status)
            checked[ed] = _read_pages(item,statuses,numbers,check)
    return checked


def show_peer(peer, statuses, opened):
    from catalog.models import Work
    loc = rebound(peer,statuses,opened=opened)
    title = Work.objects.values_list("title",flat=True).get(pk=loc["work_id"])
    return dict(id=peer["id"],title=title,exact=loc["exact"],
                pages=list(dict.fromkeys(row[0] for row in peer["segments"])),
                url=loc.get("page_url") or citation(loc))


def open_item(user, request):
    if not user.is_authenticated or not user.is_active or not all(has_capability(user,cap) for cap in
            (Capability.MANAGE_SEARCH_RUNTIME, Capability.VIEW_EVIDENCE)):
        raise PermissionError
    statuses=access_for(citation_reader(user))
    study = request.get("study","original")
    by_question = request.get("byQuestion",False)
    require(type(by_question) is bool and type(study) is str)
    groups = {}
    if by_question:
        require(study.startswith("scholar") and set(request)<={"op","study","blind","byQuestion",
                "index","decision","peer"} and ("peer" not in request or
                type(request.get("index")) is int and "decision" not in request))
        stamp,queue,scope = select_queue(study,statuses,groups=groups)
    else:
        require("peer" not in request)
        stamp,queue,scope = select_queue(study,statuses)
    name="first-read-"+digest([str(user.pk),stamp])+".jsonl"
    previous=last(BASE/name)
    index=request.get("index")
    by_id={entry["id"]:i for i,(_,entry) in enumerate(queue)}
    require(len(by_id)==len(queue))
    latest = {}
    counted = study in FIFTH or stamp in (RETURN, COMPARISON, OUTLINE, ROUTE_CHAPTER, ROUTE_EXCERPT, SCHOLAR, SCHOLAR_OUTSIDE,
                        SCHOLAR_CURRENT, SCHOLAR_CURRENT_OUTSIDE, SCHOLAR_COMPLEMENT, SCHOLAR_READING,
                        SCHOLAR_PAIRED, SCHOLAR_PAIRED_OUTSIDE, SCHOLAR_PAIRED_READING,
                        SCHOLAR_THEORY, SCHOLAR_THEORY_OUTSIDE, SCHOLAR_THEORY_READING)
    require(not by_question or (counted and by_id.keys()==groups.keys()))
    done = progress(BASE/name,stamp,by_id,latest=latest) if counted else None
    if index is None:
        if done is not None:
            index=next((n for k,n in by_id.items() if k not in done),len(queue)-1)
        else:
            index=min(len(queue)-1,by_id.get(previous.get("id"),-1)+1)
    require(type(index) is int and 0<=index<len(queue))
    question,candidate=queue[index]
    paired = None
    if by_question:
        peer = peer_candidate(queue,groups,index,latest,request["peer"]) if "peer" in request else None
        opened = question_pages([candidate,peer] if peer else [candidate],statuses)
        if peer:
            paired = show_peer(peer,statuses,opened.get(peer["edition"]))
        loc = rebound(candidate,statuses,opened=opened.get(candidate["edition"]))
    else:
        loc = rebound(candidate,statuses)
    from catalog.models import Work
    title=Work.objects.values_list("title",flat=True).get(pk=loc["work_id"])
    current_scope(scope,access_for(citation_reader(user)))
    saved=False
    if "decision" in request:
        value=decision(candidate,request["decision"],stamp,by_question=by_question)
        # Recheck after the human interaction. No claim, text, title, question or account name in a receipt.
        access = access_for(citation_reader(user))
        if by_question:
            current_scope(scope,access)
            fresh = question_pages([candidate],access)
            rebound(candidate,access,opened=fresh.get(candidate["edition"]))
        else:
            rebound(candidate,access)
        # A retry may follow a save on a different excerpt. Never drop an explicit return to untimed work.
        prior = latest.get(candidate["id"], {}) if by_question else previous
        if prior.get("measuredMs")!=value.get("measuredMs") or not all(prior.get(k)==v for k,v in value.items()):
            append(BASE,name,value)
        saved=True
    status = {}
    if done is not None:
        if saved:
            done.add(candidate["id"])
            latest[candidate["id"]]=value
        status.update(completed=len(done),previouslyRead=candidate["id"] in done)
        if by_question:
            status["questionProgress"] = question_state(queue,groups,index,latest)
            if paired is not None:
                status["peer"] = paired
        if stamp==COMPARISON and candidate["id"] in latest:
            mine = latest[candidate["id"]]
            labels = dict(zip(ROLES,("无关","背景或仅提及","限定","反证","直接回答"),strict=True))
            status["myReading"] = "　".join(
                f"{label} {labels[mine[k]['role']]}（已核 {sum(mine[k][f] for f in CHECKS)}/4）"
                for label,k in (("第一问","first"),("第二问","second")))
    return dict(id=candidate["id"],question=question,title=title,exact=loc["exact"],url=loc.get("page_url") or citation(loc),
                pages=list(dict.fromkeys(row[0] for row in candidate["segments"])),
                total=len(queue),index=index,saved=saved,**status)
