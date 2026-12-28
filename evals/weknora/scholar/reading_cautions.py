"""Read-only, post-seal diagnostics for draft dependencies behind optional citations.

No change to retrieval, no marking the blinded packets and no adjudication.
"""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

from scholar import paired_review as review
from scholar.edition_trial import key, locked, session, sha, valid

VERSION = "reading-cautions-1"


def inspect_unit(link, finding, node):
    from catalog.services.research.reading_attribution import CAUTION

    tags = set(node["tags"])
    valid(link.edition==node["edition"] and link.record==finding["record"]==node["record"]
          and not finding["hold"] and finding["voice"]=="未明"
          and not finding["publication_eligible"] and not finding["retrieval_eligible"]
          and node["approval"]=="unreviewed" and not node["speaker_verified"]
          and not node["publication_eligible"] and not node["retrieval_eligible"]
          and tags & {"blank","written"}==({"blank"} if link.needs_scope else {"written"}),
          "unbound_warning")
    marks = set()
    if CAUTION.intersection(finding["reasons"]):
        marks.add("speaker_conflict")
    if link.needs_scope:
        marks.add("empty_scope")
    if link.needs_context:
        marks.add("revisit")
    if "full" in tags:
        marks.add("filled_to_limit")
    if any(hit["where"] in {"partial","elsewhere"} for hit in node["hits"]):
        marks.add("scope_outside")
    return frozenset(marks)


def report(questions, flags):
    """One draft may be used for multiple questions and share an excerpt in different roles."""
    seen, uses, roles, tally = {}, Counter(), defaultdict(set), Counter()
    for rows in questions.values():
        units = {row["unit"] for row in rows}
        valid(len(units)==len(rows) and units<=flags.keys(),"unknown_or_duplicate")
        marks, excerpts = set(),set()
        for row in rows:
            uid = row["unit"]
            valid(row["state"]=="machine_draft" and row["evidence"],"not_machine_evidence")
            evidence = [(item["excerpt"],item["role"]) for item in row["evidence"]]
            stamp = (row["version"],evidence)
            valid(seen.setdefault(uid,stamp)==stamp,"changed_evidence")
            for pid,role in evidence:
                roles[pid].add(role)
                excerpts.add(pid)
            marks.update(flags[uid])
            uses.update(flags[uid])
        tally.update(questions=1,nonempty=int(bool(rows)),uses=len(rows),excerpts=len(excerpts),
                     uses_flagged=sum(bool(flags[uid]) for uid in units),
                     any_flag=int(bool(marks)),all_flagged=int(bool(rows) and all(flags[u] for u in units)))
        tally.update("questions_"+k for k in marks)
    distinct = Counter(k for uid in seen for k in flags[uid])
    return dict(tally,drafts=len(seen),flagged_drafts=sum(bool(flags[u]) for u in seen),
                unique_excerpts=len(roles),different_roles=sum(len(v)>1 for v in roles.values()),
                by_draft=dict(distinct),by_use=dict(uses))


def rebound(check, store, handle):
    """Reopen a checksum-bound comparison after both shards and the blind panel exist."""
    from django.db import connection
    from catalog.services.research import result_readings as results
    from catalog.services.retrieval.route_search import tokens

    with connection.cursor() as cursor:
        cursor.execute("show transaction_read_only")
        valid(cursor.fetchone()[0]=="on","database_not_readonly")
    receipt = store.get(handle)
    valid(key(receipt)==handle and receipt["pilot"] is False and receipt["policy"]==review.POLICY
          and receipt["academic_scores"] is None and receipt["publication"] is False
          and receipt["code"]==[sha(Path(m.__file__)) for m in (review,review.panel,review.study)],
          "wrong_receipt")
    study = review.study
    exposure,origin = receipt["exposure"],receipt["origin"]
    with study.study(), patch.multiple(review.panel,ROOT=study.ROOT,EXPOSURE=exposure):
        data = review.read_comparison(exposure,origin)
        opened = review.panel.reopen(check,store)
    _,plan,pool,records,_,_,_,items,access,live,watch,budget = opened
    g,admin,books,permissions,view,current,identity,_,_,graph = study.current_routes.prepare(
        watch,store,plan["source"],with_graph=True)
    valid(books==items and permissions==access and key(identity)==plan["identity"],"different_material")
    scope = {b["edition"]:b["revision"] for b in items}
    packet = locked(study.ROOT/("reading-"+origin+".json"),receipt["packet"])
    prompts = pool["questions"]
    cards = {p["question"]:p for p in packet["items"]}
    valid(scope==packet["scope"] and len(scope)==58 and prompts==packet["prompts"]
          and cards.keys()==prompts.keys()==records.keys()==data["details"].keys()
          and len(cards)==len(packet["items"])==48,"different_questions")
    engine = results.ResultReadings(admin,g,view,graph,watch)
    seal = key([review.POLICY,origin,pool["stamp"],key(identity)])
    answers, groups, links = {},{},{}
    for i,(qid,r) in enumerate(records.items(),1):
        watch()
        q = prompts[qid]
        hits = {d:r["refs"][d] for d in r["arms"]["C"]}
        deep = {d:r["refs"][d] for d in r["arms"]["D2"]}
        old = data["details"][qid]
        valid(key([list(hits),hits])==old["order"],"changed_order")
        primary = engine.resolve(hits)
        reply = engine.companion(hits,q)
        valid(key(reply)==old["reply"] and key([list(hits),hits])==old["order"],"changed_suggestion")
        counts = study.companion_reading.inspect(view,graph,hits,primary,reply,tokens(q))
        card,hidden,points = review.reading_ticket(seal,qid,scope,hits,deep,primary,reply)
        valid(card==cards[qid] and not groups.keys() & hidden.keys() and
              all(old["counts"][k]==v for k,v in (dict(counts)|points).items()),"changed_packet")
        groups.update(hidden)
        answers[qid] = reply["units"]
        for row in reply["units"]:
            uid = row["unit"]
            links[uid] = graph.links[uid]
        if i%4==0:
            current()
            live()
            budget.measure(i,"reading-cautions")
            print("bound",i,flush=True)
    valid(groups==receipt["groups"] and study.current_routes.fingerprint(view)==identity["routes"],
          "different_evidence")
    current()
    live()
    # Release the search view and candidate windows before reopening affected books.
    return answers,links,items,access,identity,current,live,watch


def run(check,store,handle):
    import book_review_desk as local
    from catalog.services.research import reading_attribution as voice,scope_evidence as scope
    from catalog.services.retrieval import route_documents
    from django.contrib.auth import get_user_model

    def code():
        return [sha(Path(p)) for p in (__file__,voice.__file__,scope.__file__,local.__file__,
                                          review.study.current_routes.__file__,review.__file__)]
    before = code()
    questions,links,items,access,identity,current,live,watch = rebound(check,store,handle)
    snapshot = local.latest()
    head,receipt = local.compilation(snapshot)
    valid(head["checkpoint"]==identity["source"]==key(receipt),"different_checkpoint")
    def fresh():
        watch()
        current()
        live()
        admin = get_user_model().objects.get(username="stl-test-admin",is_active=True)
        valid(set(route_documents.available(admin))==set(access),"denied")

    by_edition = defaultdict(set)
    for uid,link in links.items():
        by_edition[link.edition].add(uid)
    flags = {}
    for item in items:
        ed = item["edition"]
        if ed not in by_edition:
            continue
        fresh()
        records = []
        part = local.artifact(receipt["books"][ed])
        view = local.reopen(item,access,part,snapshot[1]["index"][ed],by_edition[ed],watch,records)
        valid(view.entries.keys()==by_edition[ed],"unavailable_draft")
        findings = voice.assess(view.book,part,records,local.artifact,watch)
        for record in records:
            if record["id"] not in view.packets:
                continue
            for node,_ in scope.inspect(view,record,watch):
                uid = node["target"]
                link = links[uid]
                uses = tuple((p["ref"]["id"],p["role"]) for p in view.entries[uid]["selected"])
                valid(uid not in flags and link.evidence==uses and node["edition"]==ed,"changed_uses")
                flags[uid] = inspect_unit(link,findings[uid],node)
        del records,view,findings
    valid(links.keys()==flags.keys() and code()==before,"incomplete")
    counts = report(questions,flags)
    audit = dict(version=VERSION,packet_receipt=handle,source=identity["source"],program=before,
                 editions=len(by_edition),counts=counts,assignment=key({k:sorted(v) for k,v in flags.items()}),
                 academic_scores=None,model_calls=0,publication=False)
    uid = key(audit)
    fresh()
    store.put(uid,audit)
    valid(store.get(uid)==audit,"lost_receipt")
    print("cautions",uid,len(by_edition),counts,flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("receipt")
    args = cli.parse_args()
    session.safe(lambda:session.protected("reading-cautions",False,lambda f,s:run(f,s,args.receipt)))
