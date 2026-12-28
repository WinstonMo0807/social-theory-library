"""Serial verification of same-edition reading paths, including editions with no eligible seeds.

Save only opaque card identifiers and counts. A later materialization is never a permission to read.
"""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from books import term_census
from contexts.session import protected, safe
from d2_discourse_plan import key, sha, valid
from d2_scholar_trial import limited


def inspect(edition,records,blocked,watch):
    from catalog.services.research import book_revisit as br
    from catalog.services.retrieval import argument_roles as roles
    review = br.Revisit(edition,records,blocked,watch)
    book = edition.book
    flags = [seg for r in records for ref in r["context"] if ref["id"] in blocked for seg in ref["segments"]]
    stats = Counter()
    ids,units,targets = [],set(),{}
    for group,seed,hit in review.candidates("",watch):
        watch()
        graph,node,left,right,line,cues = review.bind(group,seed,hit)
        entry = edition.view.entries[seed.unit]
        valid(seed.part in entry["selected"] and seed.part["role"]=="supports"
              and node["subject"]==seed.unit and node["target"]==line["id"]
              and group[0]=="object" and group[1]!="work" and node["edition"]==book.source["edition"]
              and node["meaning"]=="unverified" and not any(node[k] for k in (
                  "speaker_verified","retrieval_eligible","publication_eligible")), "wrong_path")
        roles.interval(book,seed.part["ref"],left)
        roles.interval(book,line,right)
        pos, = line["segments"]
        record = edition.parents[seed.unit]
        valid(pos["page_number"] not in {s["page_number"] for r in record["context"] for s in r["segments"]}
              and not any(s["page_id"]==pos["page_id"] and s["start"]<pos["end"]
                          and pos["start"]<s["end"] for s in flags), "reused_context")
        # Replay the prior early-exit conditions without rescanning the book.
        # Count paths, not distinct texts or judgements of relevance.
        _,stop,marks,forms = hit.row
        valid(pos["end"]==stop and hit.right<=stop,"crossed_cut")
        first = {br.terms.ctx.ROLES[k]:(a,b) for k,a,b in marks}
        matches_first = 0
        nearby = roles.nearby(book,line,right)
        for role,ref in cues.items():
            roles.interval(book,line,ref)
            valid(nearby.get(role)==ref and role in first and node in graph.backlinks(ref["id"]),
                  "detached_cue")
            segment, = ref["segments"]
            matches_first += int(first[role]==(segment["start"],segment["end"]))
            stats["cue_"+role] += 1
        if any(b>stop for _,_,b in forms):
            stats["previously_skipped_at_cut"] += 1
        elif not matches_first:
            stats["previously_skipped_later_clause"] += 1
        elif matches_first<len(cues):
            stats["existing_path_with_extra_cue"] += 1
        valid(all(node["id"] in graph.affected([ref]) for ref in
                  [node["subject"],record["id"],edition.index.fingerprint,*node["refs"]]), "missing_backlink")
        if not ids:
            for changed in [book.snapshot,seed.unit,seed.part["ref"]["id"],pos["page_id"],
                            right["id"],next(iter(cues.values()))["id"],edition.index.fingerprint]:
                valid(review.bind(group,seed,hit,withdrawn=[changed]) is None, "retired_link")
            valid(review.bind(group,seed,hit,withdrawn=["unrelated"])[1]==node, "unrelated_change")
        units.add(seed.unit)
        targets.setdefault(line["id"],{}).setdefault(seed.unit,[]).append(node["id"])
        ids.append(node["id"])
        stats["different_form"] += int(book.verify(left)!=book.verify(right))
    valid(len(ids)==len(set(ids)), "duplicate_card")
    stats.update(cards=len(ids),units=len(units),targets=len(targets),
                 readings=sum(map(len,targets.values())),shared=sum(len(v)>1 for v in targets.values()))
    return dict(cards=ids,targets=list(targets),paths=targets,counts=dict(stats))


# The earlier, fully audited grouped format has no per-book content keys.
# Accept only that exact report under its original program and the same runtime modules.
GROUPED_BASE = "ddffcaf33be41e389eb2cc6d501289787e982b8e79cfd19ec4fda807fd1e3e70"
GROUPED_PROGRAM = "5be8177df54391c2c0260e2b24ed05235abb45ff813d376fdd9e0be29ec2fda1"


def equivalent(ed, old, new, prior_policy, policy, register, part, snapshot):
    """A change in one draft's eligibility can remove paths without changing its words."""
    current = new["books"][ed]
    if old["books"][ed]!=current:
        return False
    valid(register["part"]==current and register["edition"]==part["edition"]==ed
          and snapshot==register["snapshot"]==part["entry"]["snapshot"],"different_register")
    units = {use[0] for row in register["rows"] for use in row[7]}
    valid(len(units)==part["summary"]["counts"]["drafts"],"incomplete_unit_set")
    # Layout can hold a sentence used solely as input, without a direct excerpt.
    local_ids = {row[3] for row in register["rows"]}
    def local(p):
        visible = p["disputed"]["units"]
        return (p["by_edition"].get(ed,[]),local_ids & p["contexts"].keys(),
                {u:visible.get(u) for u in units})
    return local(prior_policy)==local(policy)


def previous_rows(previous,context,code,policy,store,watch):
    """Reuse only verification results. Never satisfy a reader request from a saved audit."""
    import book_review_desk as ui
    from catalog.services.research import reading_register as rr
    from catalog.services.semantic_search import viewer_access_statuses
    from d2_discourse_plan import BASE,desk
    report = ui.artifact(previous)
    program = GROUPED_PROGRAM if previous==GROUPED_BASE else sha(Path(__file__))
    old_scope = {k:report[k] for k in context}
    valid(report["code"]==code and not report["publication"] and report["academic_acceptance"] is None
          and report["rule"]==key([code,old_scope,program,sha(Path(term_census.__file__))])
          and all(context[k]==report[k] for k in ("manifest","vocabulary")),"different_rules")
    old,new = (ui.artifact(c["source"]) for c in (old_scope,context))
    prior_policy = ui.artifact(report["layout"])
    valid(old["origin"]==new["origin"] and new["origin"]["code"]==rr.bc.signature()
          and new["books"].keys()==old["books"].keys()==report["cards"].keys()
          and prior_policy["source"]==report["source"] and prior_policy["knowledge"]==report["knowledge"]
          and prior_policy["code"]==policy["code"],"different_compilation")
    status = desk.last(BASE/rr.STATUS)
    current = rr.available(status,{k:context[k] for k in ("source","knowledge","layout")},ui.artifact)
    valid(current and current["index"].keys()==new["books"].keys(),"refresh_register_first")
    access = viewer_access_statuses(authenticated=True)
    def get(n,item,rule):
        watch()
        ed = item["edition"]
        stamp = new["books"][ed]
        if old["books"][ed]!=stamp:
            return None
        index = current["index"][ed]
        valid(index["part"]==stamp,"different_part")
        part = ui.artifact(stamp)
        book = ui.authorized_volume(item,access,watch)
        register = ui.artifact(index["register"])
        if not equivalent(ed,old,new,prior_policy,policy,register,part,book.snapshot):
            return None
        row = (store.get(key(["book-revisit-check",report["rule"],n,ed])) if previous==GROUPED_BASE
               else ui.artifact(report["receipts"][ed]))
        valid(row and row["edition"]==ed and row["rule"]==report["rule"] and
              row["active"]==(ed in report["eligible"])==bool(part["summary"]["counts"]["drafts"])
              and all(row[k]==report[k][ed] for k in ("cards","paths","targets")),"lost_previous_rows")
        valid(desk.last(BASE/rr.STATUS)==status,"moved_register")
        return dict(row,rule=rule)
    return get


def run(check,store,args):
    import book_review_desk as ui
    from catalog.services.research import book_revisit as br, reading_attribution as ra
    watch,_ = limited(store,check)
    items,select,current,context = term_census.environment(args.after,watch)
    policy = ui.artifact(context["layout"])
    code = [sha(Path(m.__file__)) for m in (ui,br,br.terms,br.argument_roles,ra)]
    rule = key([code,context,sha(Path(__file__)),sha(Path(term_census.__file__))])
    counts = Counter()
    catalogue,eligible,targets,paths = {},[],{},{}
    opened = reused = 0
    receipts = {}
    before = previous_rows(args.previous,context,code,policy,store,watch) if args.previous else None
    for n,item in enumerate(items,1):
        current()
        ed = item["edition"]
        token = key(["book-revisit-check",rule,n,ed])
        # The full walk never reads a row copied by the incremental path.
        row = store.get(token)
        if row is None and before:
            row = before(n,item,rule)
            if row is not None:
                current()
                reused += 1
        if row is None:
            if opened==args.books:
                print("partial",len(catalogue),"next",n,"opened",opened,flush=True)
                return
            records = []
            edition,summary = select(n,{item["work"]},packets=records)
            valid(edition.book.source["edition"]==ed and edition.index.fingerprint==context["vocabulary"],
                  "wrong_edition")
            blocked = br.terms.disputed_for(policy,ed,records)
            row = dict(edition=ed,rule=rule,active=bool(summary["drafts"]),
                       **inspect(edition,records,blocked,watch))
            current()
            store.put(token,row)
            valid(row==store.get(token),"missing_receipt")
            del edition,records
            opened += 1
        valid(row["edition"]==ed and row["rule"]==rule and row["counts"]["cards"]==len(row["cards"]),
              "different_receipt")
        if row["active"]:
            eligible.append(ed)
        catalogue[ed] = row["cards"]
        targets[ed] = row["targets"]
        paths[ed] = row["paths"]
        valid(set(row["targets"])==row["paths"].keys() and len(row["targets"])==len(row["paths"])
              and Counter(p for origins in row["paths"].values() for ids in origins.values() for p in ids)
              ==Counter(row["cards"]),"lost_path")
        counts.update(row["counts"])
        receipts[ed] = key(row)
        store.put(receipts[ed],row)
        valid(ui.artifact(receipts[ed])==row,"lost_edition_receipt")
    current()
    valid(len(catalogue)==58 and ui.term_guide()[2].fingerprint==context["vocabulary"],"different_index")
    report = dict(**context,code=code,rule=rule,eligible=eligible,cards=catalogue,counts=dict(counts),
                  targets=targets,paths=paths,receipts=receipts,
                  publication=False,academic_acceptance=None)
    stamp = key(report)
    store.put(stamp,report)
    valid(ui.artifact(stamp)==report,"missing_report")
    print("complete",stamp,dict(counts),"opened",opened,"reused",reused,flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    cli.add_argument("--previous",help="Prior grouped verification. Requires the current reading register.")
    cli.add_argument("--books",type=int,choices=range(1,9),default=4)
    args = cli.parse_args()
    safe(lambda:protected("book-revisit",False,lambda check,store:run(check,store,args)))
