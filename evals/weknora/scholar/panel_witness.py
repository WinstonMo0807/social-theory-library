"""Post-seal diagnostic only. Do not expose the route or modify blind judgments.

Link exact selections from the frozen reading packet to the current authorized page
worklist. A differing block is a review prompt, not a verdict about the selected text.
"""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

from d2_ordered_wiki import sources
from d2_scholar_trial import limited
from scholar import paired_review as review, reading_outcomes
from scholar.edition_trial import StrictProbe, key, locked, session, sha, valid

STATES = {"same","spaces","segmentation","different","not_aligned","unchecked"}


def index(work):
    """Keep page identity even when two pages use the same block ID."""
    valid(work["visual_review"] is work["academic_acceptance"] is None
          and work["published"] is False,"not_private")
    states,uses,seen = {},defaultdict(set),set()
    for row in work["pages"]:
        page = row["page"]
        valid(page not in seen and row["visual_review"] is row["academic_acceptance"] is None,
              "mixed_pages")
        seen.add(page)
        for bid,cell in row["blocks"].items():
            state = cell["observation"]
            valid(state in STATES and (row["witness"] is None)==(state=="unchecked"),"bad_observation")
            states[page,bid] = state
            for _,_,rid,mid in cell["uses"]:
                valid(mid in cell["parents"],"missing_parent")
                uses[rid].add((mid,cell["parents"][mid],page,bid))
    return states,uses


def bind(ref,location,uses,off):
    rid = ref["id"]
    mid,route = location["evidence"][rid]
    valid(route and len(route)==len(ref["segments"]) and not {mid,rid}&off,"stale_position")
    expected = set()
    for seg,(j,kind,values) in zip(ref["segments"],route,strict=True):
        page = seg["page_id"]
        valid(page not in off and type(j) is int and j>=0 and values,"bad_route")
        if kind=="layer":
            valid(len(values)==2 and values[1]-values[0]==seg["end"]-seg["start"]>0,"bad_layer")
        else:
            valid(kind=="scan" and len(values)==len(set(values)),"bad_block")
            expected.update((mid,j,page,b) for b in values)
    valid(expected==uses.get(rid,set()),"moved_evidence")
    return frozenset((p,b) for _,_,p,b in expected)


def totals(rows,spots,states):
    """Question counts overlap. Neither a block nor a repeated citation is a new verdict."""
    unique = {rid for _,rid in rows}
    all_blocks = {b for rid in unique for b in spots[rid]}
    counts = Counter(states[b] for b in all_blocks)
    result = dict(occurrences=len(rows),questions=len({q for q,r in rows}),
                  excerpts=len(unique),blocks=len(all_blocks),pages=len({p for p,_ in all_blocks}),
                  block_states=dict(counts))
    for name,wanted in (("scan",STATES),("not_compared",{"unchecked"}),
                        ("discrepancy",{"different","not_aligned","segmentation"}),
                        ("text_diff",{"different"})):
        affected = {rid for rid in unique if any(states[b] in wanted for b in spots[rid])}
        result[name+"_excerpts"] = len(affected)
        result[name+"_questions"] = len({q for q,r in rows if r in affected})
    result["layer_only"] = len(unique)-result["scan_excerpts"]
    return result


def page_tasks(work,spots,states):
    goals = defaultdict(set)
    for rid,blocks in spots.items():
        for page,bid in blocks:
            goals[page].add((rid,bid))
    tasks = []
    for row in work["pages"]:
        pid,n = row["page"],row["number"]
        if pid not in goals:
            continue
        valid(type(n) is int and n>0,"bad_page_number")
        wanted = goals.pop(pid)
        labels = {states[pid,bid] for _,bid in wanted}
        tag = ("#文字差异 " if "different" in labels else "#未比对 " if "unchecked" in labels else "")
        tasks.append((tag+str(n),row,{rid for rid,_ in wanted}))
    valid(not goals,"missing_work_page")
    return tasks


def verify_pages(current,work,spots,states,items,refs,location):
    from hashlib import sha256
    import research_desk as app
    from catalog.services.academic_wiki import page_link
    from catalog.services.research import book_review
    from d2_desk_decode import decode
    from django.contrib.auth import get_user_model

    by_revision = {item["rev"]:(n,item) for n,item in enumerate(items,1)}
    valid(len(by_revision)==len(items),"mixed_revisions")
    admin = get_user_model().objects.get(username="stl-test-admin",is_active=True)
    jobs = page_tasks(work,spots,states)
    counts = Counter()
    matched = set()
    for query,row,wanted in jobs:
        current()
        ordinal,item = by_revision[row["revision"]]
        ed,n = item["edition"],row["number"]
        value = app.serve(admin,dict(op="researchDesk",discourse=True,section="continuous",
                          view="sequence",mode="book_review",focus="scan_pages",editions=[ed],query=query))
        current()
        decode(value)
        valid(not value["cursor"] and len(value["blocks"])==1,"ambiguous_page")
        block, = value["blocks"]
        top,*rest = block["proofs"]
        def link(i):
            return page_link(dict(asset=item["asset"],rev=item["rev"],segments=[dict(page_number=i)]))
        valid(top["page"]==n and top["edition"]==ed and top["url"]==link(n)
              and all(p["edition"]==ed and p["url"]==link(p["page"]) for p in rest),"wrong_page_link")
        by_key = {p["key"]:p for p in rest}
        valid(len(by_key)==len(rest),"duplicate_proof")
        expected = {(uid,role,rid) for c in row["blocks"].values()
                    for uid,role,rid,_ in c["uses"] if rid in wanted}
        hit = set()
        for origin in block["origins"]:
            uid = origin["id"]
            for (rid,role),path in zip(location["uses"][uid],origin["paths"],strict=True):
                if (uid,role,rid) not in expected:
                    continue
                pieces = [by_key[k] for k in path["proofKeys"]]
                original = refs[ed][rid]["segments"]
                signature = [(s["page_id"],p["start"],p["end"],sha256(p["exact"].encode()).hexdigest())
                             for p,s in zip(pieces,original,strict=True)]
                valid(key([item["rev"],signature])==rid and path["label"].startswith("本页第")
                      and book_review.ROLES[role] in path["label"]
                      and all(p["page"]==s["page_number"] for p,s in zip(pieces,original,strict=True)),
                      "wrong_citation")
                hit.add((uid,role,rid))
                matched.add(rid)
        valid(hit==expected and {t[2] for t in hit}==wanted,"missing_evidence")
        counts.update(pages=1,paths=len(hit),selections=len(wanted),filtered=int(query.startswith("#")))
        current()
        # Only the local operator sees edition ordinal and physical page. No questions, routes or ranks.
        print("edition",ordinal,"filter",query,flush=True)
    valid(matched=={rid for rid,cells in spots.items() if cells},"incomplete_page_check")
    return dict(counts,distinct=len(matched))


def run(check,store,args):
    import scan_page_desk as ui
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.research import book_review
    from django.db import connection
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0]=="on","readonly_required")
    watch,budget = limited(store,check)
    previous = ui.artifact(args.review)
    record = ui.artifact(previous["panel"])
    valid(key(previous)==args.review and previous["judgments"] is previous["primary_scores"] is
          previous["reading_outcomes"] is None and previous["publication"] is False
          and previous["packet"]==record["packet"] and previous["code"]==sha(Path(reading_outcomes.__file__))
          and key(record)==previous["panel"] and record["pilot"] is False and record["policy"]==review.POLICY
          and record["publication"] is False and record["academic_scores"] is None
          and record["code"]==[sha(Path(m.__file__)) for m in (review,review.panel,review.study)],
          "different_review")
    root = reading_outcomes.source_folder(record)
    packet = locked(root/("reading-"+record["origin"]+".json"),record["packet"])
    items,access,_,_,preview,edits,off,fresh = sources(watch)
    branch,receipt = ui.compilation(ui.latest())
    heads = ui.heads()
    work = ui.current_worklist(branch,heads)
    valid(work and key(work)==args.worklist and receipt["origin"]["preview"]==preview
          and receipt["origin"]["edits"]==key(edits) and len(items)==58
          and {i["edition"]:i["revision"] for i in items}==packet["scope"],"wrong_worklist")
    location = ui.artifact(work["positions"])
    active = book_review.active(branch,heads[0],ui.artifact(heads[0]["checkpoint"]))
    valid(all(location[k]==work[k] for k in ("source","knowledge","layout"))
          and not location["unresolved"] and location["uses"].keys()==active and active.isdisjoint(off),
          "stale_locators")
    def code():
        files = [__file__,reading_outcomes.__file__,ui.__file__]
        if args.verify_pages:
            import book_review_desk, d2_desk_decode, research_desk
            files.extend(m.__file__ for m in (book_review_desk,d2_desk_decode,research_desk))
            files.append(Path(ui.__file__).parent/"Sources/ResearchDesk.swift")
        return [sha(Path(p)) for p in files]
    before = code()
    def current():
        watch()
        fresh()
        valid(heads==ui.heads() and branch==ui.compilation(ui.latest())[0],"moved")
    states,uses = index(work)
    refs,spots,seen,questions = defaultdict(dict),{},set(),set()
    paths = {"all":[],"optional":[],"attached":[]}
    counts = Counter()
    for card in packet["items"]:
        current()
        qid=card["question"]
        valid(qid not in questions,"duplicate_question")
        questions.add(qid)
        for c in card["candidates"]:
            uid,ref = c["id"],c["page_source"]
            ed,rid = ref["edition"],ref["id"]
            valid(uid not in seen and uid==key([card["assessment"],rid]) and
                  refs[ed].setdefault(rid,ref)==ref and c["role"] is c["source"] is None
                  and c["adjudicated"] is False and review.pages(ref)==c["segments"]
                  and all(c[k]==ref[k] for k in ("edition","asset")) and
                  (c["revision"],c["source_revision"])==(ref["rev"],ref["revision"]),"changed_selection")
            seen.add(uid)
            group = record["groups"][uid]
            valid(group["attached"] or group["optional"],"missing_path")
            for name in paths:
                if name=="all" or group[name]:
                    paths[name].append((qid,rid))
    valid(len(questions)==len(packet["items"])==48 and questions==packet["prompts"].keys()
          and seen==record["groups"].keys() and refs.keys()<=packet["scope"].keys()
          and all(len(paths[n])==record["counts"][n] for n in ("optional","attached")),"changed_pool")
    for item in items:
        if item["edition"] not in refs:
            continue
        current()
        book = authorized_volume(item,access,watch,raw_only=True)
        for rid,ref in refs[item["edition"]].items():
            watch()
            pieces = book.verify(ref)
            counts.update(distinct=1,segments=len(pieces),characters=sum(map(len,pieces)))
            valid(rid not in spots,"duplicate_identity")
            spots[rid] = bind(ref,location,uses,off)
        del book
        budget.measure(counts["distinct"],"panel-witness")
    valid(dict(counts)==previous["actual"] and before==code(),"different_originals")
    result = {name:totals(rows,spots,states) for name,rows in paths.items()}
    current()
    desk = verify_pages(current,work,spots,states,items,refs,location) if args.verify_pages else None
    current()
    valid(before==code(),"changed_program")
    audit = dict(review=args.review,worklist=args.worklist,program=before,counts=result,originals=dict(counts),
                 publication=False,model_calls=0,academic_scores=None,visual_review=None)
    if desk is not None:
        audit["desk"] = desk
        print("desk-pages",desk,flush=True)
    stamp = key(audit)
    store.put(stamp,audit)
    current()
    valid(ui.artifact(stamp)==audit,"lost_report")
    print("witness",stamp,result,flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("review")
    cli.add_argument("worklist")
    cli.add_argument("--verify-pages",action="store_true",help="Check the local desk and print page filters only.")
    args = cli.parse_args()
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("panel-witness",False,lambda c,s:run(c,s,args)))
