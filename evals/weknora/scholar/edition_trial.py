"""Sealed theory comparison. One local query embedding, five arms, no title hints in recall."""
from argparse import ArgumentParser
from dataclasses import asdict
from decimal import Decimal
from difflib import SequenceMatcher
from functools import partial
import os
from pathlib import Path
from unittest.mock import patch

import d2_scholar_plan as first
from d2_scholar_plan import BASE, SHA, MIX, canonical, desk, freeze, key, locked, sha, valid
from contexts import session
from scholar import current_routes

PRIOR = "a922c7ac34fb8aa1a345bf7799794e4a3e14fe876788c5762424d44e300381c6"
SOURCE = BASE/"scholar-source-2"
ROOT = BASE/"scholar-trial-2"
RULE = dict(version="scholar-2", mix=MIX, authorship="catalogue-only assistant, no human grading",
            arms=dict(A="STL",B="upstream hybrid algorithm probe",C="adapted + STL",
                      D="C + shallow graph",D2="C + revalidated book originals"),
            scope="all 58, no hints", pool=32, fixed_head=8, nominations=8,
            primary="40 base questions, treat 2 possible negatives separately",
            secondary="8 paired variants in opposite shards, not independent",
            inclusion="current originals only; exclude withdrawn, disputed and heading-only routes",
            judgment="masked pooled top20 plus independent missed-source review; no machine gold",
            outcomes=["recall@20","nDCG@10","P@5","MRR","first direct","voice","limitations"],
            diagnostic="target works, separately from relevance",
            stop="no outcomes until both shards complete")


def pin(check):
    return key([RULE, PRIOR, first.pin(check), sha(Path(__file__)), sha(Path(current_routes.__file__))])


def prepare_questions(base, parallels, history, items):
    batches, labels = first.questions(base, parallels, history, items)
    prior = set(map(canonical,history))
    for group in batches:
        for text in group.values():
            q = canonical(text)
            # Explicit variants have unique wording too. Never substitute an opened query.
            for old in prior:
                if 2*min(len(q),len(old)) < .8*(len(q)+len(old)):
                    continue
                matcher = SequenceMatcher(None,q,old,autojunk=False)
                valid(matcher.quick_ratio() < .8 or matcher.ratio() < .8, "near_duplicate")
    return batches, labels


def seal(check, store, locator):
    from d2_work import shelf
    items,_,current = shelf(check)
    receipt = store.get(locator)
    valid(key(receipt)==locator and receipt["kind"]=="quotation_check_only"
          and receipt["reader_denied"] is True and receipt["models"]==0
          and receipt["academic_acceptance"] is None, "wrong_locator")
    identity = receipt["identity"]
    valid(identity["code"][0]==sha(Path(current_routes.__file__)) and identity["counts"]["editions"]==58
          and identity["publication"] is False, "changed_locator")
    heads(identity)
    prior = first.previous(items)
    old = locked(first.ROOT/"plan.json",PRIOR)
    for i,tag in enumerate(old["batches"],1):
        group = locked(first.ROOT/str(i)/"queries.json",tag)
        valid(len(group)==24 and all(qid==key(["trial-2",q]) for qid,q in group.items()), "changed_prior")
        prior.extend(canonical(q) for q in group.values())
    valid(len(prior)==519, "wrong_exclusions")
    desk.verify_directory(SOURCE)
    files = [SOURCE/k for k in ("prompts.tsv","parallels.tsv")]
    valid(all(not f.is_symlink() and f.is_file() and not f.stat().st_mode & 0o077 for f in files),
          "private_input")
    batches, labels = prepare_questions(*(f.read_text() for f in files),prior,items)
    program = pin(check)
    current()
    ROOT.mkdir(mode=0o700, exist_ok=True)
    desk.verify_directory(ROOT)
    hashes = []
    for n,batch in enumerate(batches,1):
        folder = ROOT/str(n)
        folder.mkdir(mode=0o700,exist_ok=True)
        desk.verify_directory(folder)
        hashes.append(freeze(folder/"queries.json",batch))
    plan = dict(protocol=RULE,code=program,scope=SHA,locator=locator,identity=key(identity),
                source=identity["source"],batches=hashes,exclusions=key(sorted(prior)),
                labels=freeze(ROOT/"hypotheses.json",labels))
    current()
    heads(identity)
    print("sealed",freeze(ROOT/"plan.json",plan),len(prior),len(set(prior)),flush=True)


def heads(identity):
    from catalog.services.research import book_compilation, book_review, scan_dependencies
    for field,mod in (("source",book_compilation),("knowledge",book_review),("layout",scan_dependencies)):
        valid(desk.last(BASE/mod.STATUS)["checkpoint"]==identity[field], "different_reading")


def open_plan(check,stamp):
    desk.verify_directory(ROOT)
    plan = locked(ROOT/"plan.json",stamp)
    valid(plan["scope"]==SHA and plan["protocol"]==RULE and plan["code"]==pin(check)
          and len(plan["batches"])==2, "different_study")
    batches = []
    for n,tag in enumerate(plan["batches"],1):
        folder = ROOT/str(n)
        desk.verify_directory(folder)
        batch = locked(folder/"queries.json",tag)
        valid(len(batch)==24 and all(k==key(["trial-2",q]) for k,q in batch.items()),"invalid_batch")
        batches.append(batch)
    valid(not batches[0].keys() & batches[1].keys(),"duplicate")
    return plan,batches

def check_excerpts(check,guide,g,admin,items,access,controls,current):
    from collections import Counter, defaultdict
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.retrieval import excerpt_readback, route_documents, reading_routes
    by_ed = defaultdict(list)
    stats = Counter()
    hits = {t[2] for t in controls["trials"] if t[0]=="shelf"}
    valid(len(hits)==controls["outcomes"]["controls"] and hits<=guide.positions.keys(), "changed_controls")
    for pid,row in guide.positions.items():
        by_ed[row["proof"]["edition"]].append(pid)
    expected = route_documents.expected_scope(admin,guide,g)
    valid(set(access)==set(expected[0]),"scope_moved")
    for n,item in enumerate(items,1):
        ed = item["edition"]
        if ed not in by_ed:
            continue
        current()
        book = authorized_volume(item,access,check,raw_only=True)
        pages = by_ed[ed]
        ids = {d for pid in pages for d in guide.positions[pid]["windows"]}
        docs = route_documents.reconstruct(guide,g,*expected,sorted(ids),check)
        valid(docs.keys()==ids,"missing_anchor")
        stats["documents"] += len(docs)
        for pid in pages:
            check()
            row = guide.positions[pid]
            proof = row["proof"]
            windows = {d:guide.documents[d] for d in row["windows"]}
            result = excerpt_readback.from_windows(book,[proof],windows,generation=guide.generation)
            valid(set(result)=={pid},"incomplete_excerpt")
            hit = result[pid]
            text = "".join(hit["segments"])
            valid(hit["coverage"]["whole"]==row["whole"] and len(hit["source_spaces"])==row["spaces"]
                  and sorted(reading_routes.tokens(text))==row["words"],"changed_evidence")
            stats["positions"] += 1
            stats["cross_page"] += int(len({s["page_number"] for s in proof["segments"]})>1)
            stats["segments"] += len(hit["segments"])
            if not row["whole"]:
                kind = "space_gap" if hit["source_spaces"] else "split"
                stats[kind] += 1
                if pid in hits:
                    stats["control_"+kind] += 1
        del book, docs
        if n%4==0:
            print("locator edition",n,flush=True)
    current()
    valid(stats["positions"]==len(guide.positions) and stats["documents"]==len(guide.documents)
          and route_documents.expected_scope(admin,guide,g)==expected,"lost_positions")
    return dict(stats)


def open_guide(check,store,plan):
    previous = store.get(plan["locator"])
    valid(key(previous)==plan["locator"] and key(previous["identity"])==plan["identity"],"wrong_locator")
    heads(previous["identity"])
    g,admin,items,access,guide,current,identity,_,_ = current_routes.prepare(check,store,plan["source"])
    valid(identity==previous["identity"],"different_routes")
    return g,admin,items,access,guide,current,previous


def bind(check,store,stamp):
    from catalog.services.retrieval import route_documents
    plan,batches = open_plan(check,stamp)
    g,admin,items,access,guide,current,previous = open_guide(check,store,plan)
    stats = check_excerpts(check,guide,g,admin,items,access,previous,current)
    print("originals",stats,flush=True)
    # No target book, relevance labels or scores. Freeze only a digest per ordered nomination set.
    bindings = {}
    for batch in batches:
        for qid,q in batch.items():
            def calculate():
                offers,rows = route_documents.resolve(admin,guide,g,q,check)
                valid([o.document for o in offers]==[r["id"] for r in rows],"wrong_order")
                return dict(plan=stamp,qid=qid,offers=key([asdict(o) for o in offers]))
            row = store.step("scholar-current",key(["scholar-current",stamp,qid]),calculate,current)
            valid(row["qid"]==qid and row["plan"]==stamp and qid not in bindings, "changed_binding")
            bindings[qid]=row["offers"]
            if len(bindings)%4==0:
                current()
                print("checked",len(bindings),flush=True)
    current()
    valid(len(bindings)==48 and plan["code"]==pin(check),"incomplete_binding")
    result = dict(plan=stamp, identity=plan["identity"],bindings=bindings,originals=stats)
    print("binding",freeze(ROOT/"bindings.json",result),flush=True)


def attest(plan,stamp,binding,batches):
    data = locked(ROOT/"bindings.json",binding)
    valid(data["plan"]==stamp and data["identity"]==plan["identity"] and len(batches)==2
          and data["bindings"].keys()==batches[0].keys()|batches[1].keys()
          and len(data["bindings"])==48 and all(isinstance(v,str) and len(v)==64 and
              set(v)<=set("0123456789abcdef") for v in data["bindings"].values()), "wrong_bindings")
    return data["bindings"]

class StrictProbe(session.Probe):
    """Keep the lower of the inherited ceiling and this invocation's one GiB allowance."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.limit = min(self.limit,Decimal("4847.31"))

    def read(self):
        level = super().read()
        if level == 2:
            self.reason = "pressure"
            return "warning"
        return level


def retrieve(monitor,stamp,binding,number):
    from readonly import g
    from django.conf import settings
    from urllib.parse import urlsplit
    from theory_jobs import Archive
    import d2_third as third
    import d2_unseen_matrix as matrix
    from d2_route_matrix import supplement
    from d2_scholar_trial import headroom
    from d2_scholar_review import stages
    from catalog.services.retrieval import route_documents,route_budget
    from matched_shelf import verified
    from d2_voice_cycle import resident
    from resource_cycle import inactive, host
    from books.argument_length import room_for_model
    import theory_matrix

    check = monitor.check
    for url in (settings.DISCOVERY_INFERENCE_URL, settings.MEILISEARCH_URL):
        valid(urlsplit(url).hostname in ("127.0.0.1","localhost","::1"),"outside_local")
    plan,batches = open_plan(check,stamp)
    expected = attest(plan,stamp,binding,batches)
    if not inactive() or resident(check) or not room_for_model(host.sample({})):
        raise InterruptedError("busy")
    headroom(check,monitor)
    folder = ROOT/str(number)
    with Archive(BASE/"artifacts") as store:
        watch,budget = current_routes.limited(store,check)
        generation,admin,items,access,guide,current,_ = open_guide(watch,store,plan)
        valid(generation==g, "wrong_generation")
        data = dict(plan=stamp,code=plan["code"],binding=binding,number=number,
                    questions=plan["batches"][number-1],identity=plan["identity"])
        seal = freeze(folder/"seal.json",data)
        print("shard",number,seal,flush=True)
    allowed = {i["edition"]:i for i in items}
    original = theory_matrix.trial
    def trial(q,generation,books,perms,request,guard,graph,vector,reverse):
        qid = key(["trial-2",q])
        valid(generation==g and books==items and perms==access and qid in batches[number-1],"scope")
        current()
        row = original(q,g,books,perms,request,guard,graph,vector,reverse)
        audit = []
        with patch.object(route_documents,"admit",partial(route_budget.admit,audit=audit.append)):
            extra = supplement(q,row,guide,admin,g,access,allowed,current)
        missing = [o["document"] for o in extra["offers"] if o["document"] not in row["refs"]]
        if missing:
            row["refs"].update(verified(g,missing,access,allowed,watch))
        row["route"] = dict(extra,accounting=audit)
        stages(row,expected[qid])
        budget.measure(1,"query")
        return row
    cwd = Path.cwd()
    try:
        with patch.object(theory_matrix,"trial",trial), patch.multiple(
                matrix,ROOT=folder,pin=pin,locked=lambda name,sig:locked(folder/name,sig)):
            third.retrieve(watch,monitor,data,seal)
        current()
    finally:
        os.chdir(cwd)


def run(args):
    os.umask(0o077)
    with patch.object(session,"Probe",StrictProbe):
        if args.mode=="seal":
            return session.protected("scholar-2-seal",False,lambda check,store:seal(check,store,args.digest))
        if args.mode=="bind":
            return session.protected("scholar-2-bind",False,lambda check,store:bind(check,store,args.digest))
    valid(args.mode=="retrieve" and args.number in (1,2) and args.binding,"missing_shard")
    desk.verify_directory(ROOT)
    probe = StrictProbe()
    try:
        with session.TrialGuard(ROOT,"scholar-2",read=probe.read) as monitor:
            retrieve(monitor,args.digest,args.binding,args.number)
    except InterruptedError:
        desk.append(BASE,"context-session.deferred.jsonl",dict(step="scholar-2",number=args.number,
                    pressure=probe.pressure,swap_mib=str(probe.used),limit_mib=str(probe.limit),
                    reason=probe.reason or "idle_or_budget"))
        raise


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("mode",choices=("seal","bind","retrieve"))
    parser.add_argument("digest")
    parser.add_argument("--number",type=int,choices=(1,2))
    parser.add_argument("--binding")
    args = parser.parse_args()
    session.safe(lambda:run(args))
