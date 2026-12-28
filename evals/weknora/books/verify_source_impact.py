"""Check a local draft graph against actual OCR blocks, then pause and restore overlapping sources.

No publication, changed reading, remote call or relocation of an academic citation.
"""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from unittest.mock import patch

from books import knowledge
from scholar import current_routes
from scholar.edition_trial import BASE, StrictProbe, desk, key, session, sha, valid


def select(effects,active,targets):
    """Use two distinct disputes. Prefer partially shared consequences affecting a working page."""
    groups = {}
    for name, effect in sorted(effects.items()):
        affected = effect.affected & active
        if affected:
            groups.setdefault(affected,name)
    best = None
    for (left,a),(right,b) in combinations(groups.items(),2):
        shared = left & right
        if shared and left-right and right-left:
            rank = (-len(shared & targets),-len(shared),-len((left|right)&targets),a,b)
            if best is None or rank < best:
                best = rank
    valid(best is not None,"no_overlapping_disputes")
    return best[-2:]


def check_comparisons(clone,effects,state,original,live,baseline,verified,check,current):
    """A held target must not remove an independent excerpt, even when other sources stay held."""
    from catalog.services.research import scan_dependencies
    record = clone.task.readings
    pages = dict(record.pages)
    index = record.index
    active = set(pages)
    rows = [(uid,e,src,dst) for uid,page in pages.items() for e,src,dst in page.comparisons]
    def edition(pid):
        return index.guide.positions[pid]["proof"]["edition"]
    def cross(paths):
        return sum(edition(a)!=edition(b) for _,_,a,b in paths)
    cases = [(name,[(u,e,s,d) for u,e,s,d in rows if d in effect.targets and u not in effect.affected])
             for name,effect in sorted(effects.items()) if effect.targets]
    observed = {r for _,paths in cases for r in paths}
    counts = dict(scanned=len(cases),with_independent_origins=sum(bool(p) for _,p in cases),
                  all_links=len(rows),all_cross=cross(rows),distinct_live_links=len(observed),
                  cross=cross(observed),tested=False)
    if not observed:
        return counts
    current()
    name,paths = max(cases,key=lambda pair:(cross(pair[1]),len(pair[1])))
    effect = effects[name]
    origins = {u for u,_,_,_ in paths}
    original_version = state[0]
    state[:] = [key([original_version,"target",name]),original | effect.dependencies]
    clone.task.sync()
    valid(all(record.get(u) is None and u in record.pending for u in origins),"stale_link_before_check")
    after = knowledge.check_links(clone,verified,check)
    expected = active-effect.affected
    valid(after["units"].keys()==expected,"unrelated_draft_missing")
    material = scan_dependencies.render(clone,expected,check)
    reduced = record.available(check)
    valid(not effect.targets.intersection(reduced.positions),"stale_target")
    for uid in expected:
        old,new = pages[uid],record.pages[uid]
        valid(new.originals==old.originals,"lost_origin")
        valid(new.comparisons==tuple(r for r in old.comparisons if r[2] not in effect.targets),
              "stale_or_lost_comparison")
    retained = {(path["unit"],path["edge"],path["origin"],pid)
                for pid,group in reduced.paths.items() for path in group if path["edge"]}
    valid(retained=={r for r in rows if r[0] in expected and r[3] not in effect.targets},
          "lost_or_stale_comparison_path")
    current()
    state[:] = [key([original_version,"release",name]),original]
    clone.task.sync()
    valid(all(record.get(u) is None and u in record.pending for u in origins),"early_link_restore")
    valid(knowledge.check_links(clone,verified,check)==live and record.pages==pages
          and scan_dependencies.render(clone,active,check)==baseline,"comparison_restore")
    counts.update(tested=True,source=key(name),held_links=len(paths),held_cross=cross(paths),
                  origins=len(origins),other_drafts_held=len(active-expected),routes=material["routes"],
                  positions=material["positions"],restored=True)
    return counts


def exercise(graph,effects,links,available,live,check,current):
    from catalog.services.research import book_knowledge as bk, source_use_impact as impact, scan_dependencies
    task = graph.task
    reading = task.readings
    index = reading.index
    saved = task.sync()
    active = set(live["units"])
    left,right = select(effects,active,set(task.targets))
    state = list(reading.state)
    original = state[1]
    # A separate, private authority keeps the live graph and every existing hold untouched.
    clone = bk.BookKnowledge(index.guide,links,list(task.pages.values()),available,lambda:tuple(state),check)
    record = clone.task.readings
    verified = set(reading.available(check).positions)
    valid(knowledge.check_links(clone,verified,check)==live,"wrong_initial_state")
    baseline = scan_dependencies.render(clone,active,check)
    result = []
    prior = None
    prior_units = active
    for step,selected in enumerate(((left,),(left,right),(right,),()),1):
        current()
        effect = impact.Exposure.merge(effects[j] for j in selected)
        predicted = impact.preview(index,effect)
        missing = effect.affected & active
        state[:] = [key([saved[0],step,selected]),original | effect.dependencies]
        clone.task.sync()
        valid(missing<=record.blocked.blocks and all(record.get(uid) is None for uid in missing),
              "exposed_draft")
        expected = active-missing
        for uid in expected-prior_units:
            valid(record.get(uid) is None and uid in record.pending,"restored_without_validation")
        valid(not set(record.pages)-expected,"stale_after_hold")
        checked = knowledge.check_links(clone,verified,check)
        valid(checked["units"].keys()==expected,"wrong_rebuild")
        delta = bk.delta(live,checked)
        changes = set(delta["pages"]["changed"])
        valid(changes=={task.targets[u] for u in missing if u in task.targets},"wrong_wiki_scope")
        material = scan_dependencies.render(clone,expected,check)
        guide = record.available(check)
        valid(not effect.targets.intersection(guide.positions),"surviving_target")
        retained = {index.route_keys[path["unit"],path["origin"],pid,path["edge"]]
                    for pid,paths in guide.paths.items() for path in paths}
        valid(retained==index.endpoints.keys()-record.blocked.routes,"missing_or_stale_route")
        if selected:
            valid(prior!=checked,"no_change")
        else:
            valid(live==checked and material==baseline,"incomplete_restoration")
        result.append(dict(held=len(selected),affected=len(missing),removed=len(prior_units-expected),
                           restored=len(expected-prior_units),active=len(expected),changed_sheets=len(changes),
                           routes=material["routes"],positions=material["positions"],
                           comparisons=len(predicted.blocks-index.originals.keys())))
        prior,prior_units = checked,expected
    comparisons = check_comparisons(clone,effects,state,original,live,baseline,verified,check,current)
    valid(task.sync()==saved and graph.snapshot()==live,"mutated_authority")
    current()
    return dict(chosen=[key(left),key(right)],steps=result,comparisons=comparisons,
                shared=len(effects[left].affected & effects[right].affected & active))


def run(check,store,checkpoint):
    from catalog.models import RevisionPage
    from catalog.services.research import book_review, source_use_impact as impact, scan_worklist
    import scan_page_desk as ui

    state = ui.heads()
    valid(state[-1]["checkpoint"]==checkpoint,"wrong_worklist")
    branch,receipt = ui.compilation(ui.latest())
    work = ui.current_worklist(branch,state)
    valid(work and work["source"]==branch["checkpoint"],"stale_worklist")
    def code():
        return [sha(Path(path)) for path in (__file__,impact.__file__,scan_worklist.__file__,ui.__file__,
                book_review.__file__,knowledge.__file__,current_routes.__file__)]
    start = code()
    watch,budget = current_routes.limited(store,check)
    _,_,items,access,guide,fresh,identity,_,_,graph = current_routes.prepare(
        watch,store,work["source"],with_graph=True)
    def current():
        fresh()
        valid(ui.heads()==state,"changed_receipt")
    current()
    live = graph.snapshot()
    active = set(live["units"])
    index = graph.task.readings.index
    public = {tuple(i[k] for k in ("edition","asset","rev")) for i in items if i["access"]=="public"}
    valid(len(items)==58 and identity["knowledge"]==work["knowledge"] and
          identity["layout"]==work["layout"] and len(active)==identity["counts"]["eligible"],"changed_graph")
    groups,other = defaultdict(list),defaultdict(list)
    for row in work["pages"]:
        groups[row["revision"]].append(row)
    for pid in {dst for edges in index.edges.values() for src,dst in edges.values()}:
        proof = index.guide.positions[pid]["proof"]
        other[proof["edition"]].append(proof)
    effects,stats,all_units = {},Counter(),set()
    allpairs = Counter()
    for n,item in enumerate(items,1):
        watch()
        ed = item["edition"]
        part = ui.artifact(receipt["books"][ed])
        if not part["entry"]["bindings"]:
            continue
        current()
        book,records,_,_ = knowledge.reopen(item,access,part,watch)
        view = book_review.EditionReview(book,records,graph.links.keys(),watch)
        valid(not all_units.intersection(view.entries),"repeated_unit")
        all_units.update(view.entries)
        inputs = impact.InputRanges(view,records,watch)
        for proof in other[ed]:
            inputs.compare(proof)
        pairs = defaultdict(list)
        for uid,entry in view.entries.items():
            for piece in entry["selected"]:
                pairs[piece["parent"]["id"]].append((uid,piece["ref"]["id"],piece["role"]))
                allpairs["uses"] += 1
        for group in pairs.values():
            for (u,a,x),(v,b,y) in combinations(group,2):
                if u==v:
                    continue
                kind = "same" if a==b else "distinct"
                allpairs[kind]+=1
                if x!=y:
                    allpairs[kind+"_different_role"]+=1
        parents = {p["id"]:p for rec in records for p in rec["context"]}
        for row in groups.get(item["rev"],()):
            watch()
            pid = row["page"]
            snap = RevisionPage.objects.get(pk=pid,document_revision_id=item["rev"])
            spans,_ = ui.page_blocks(book,row,snap,parents)
            ui.bindings(view,row,snap,spans)
            for bid,(a,b,_) in spans.items():
                watch()
                effect = inputs.affected(pid,row["number"],a,b)
                cell = row["blocks"][bid]
                valid(effect.uses==frozenset(map(tuple,cell["uses"])) and (pid,bid) not in effects,
                      "changed_block")
                effects[pid,bid] = effect
                change = impact.preview(index,effect)
                stats.update(blocks=1,with_direct=int(bool(effect.direct)),
                             with_elsewhere=int(bool(effect.same_sentence)),with_context=int(bool(effect.context)),
                             with_comparisons=int(bool(effect.targets)),direct=len(effect.direct),
                             elsewhere=len(effect.same_sentence),context=len(effect.context),
                             touched_routes=len(change.routes),active=len(effect.affected & active),
                             missed_using_direct_only=len((effect.affected-effect.direct)&active))
            stats["pages"]+=1
        del book,records,view,inputs,parents
        if n%4==0:
            budget.measure(n,"source-impact")
            print("checked edition",n,flush=True)
    current()
    valid(stats["blocks"]==work["counts"]["blocks"] and stats["pages"]==len(work["pages"])
          and stats["with_direct"]==work["counts"]["cited_blocks"] and all_units==graph.links.keys(),
          "missing_block_or_draft")
    print("traced",dict(stats),dict(allpairs),flush=True)
    trial = exercise(graph,effects,graph.links,public,live,watch,current)
    valid(start==code() and current_routes.fingerprint(guide)==identity["routes"],"program_or_guide_changed")
    data = dict(code=start,worklist=checkpoint,source=key(identity),counts=dict(stats),pairs=dict(allpairs),
                trial=trial,online=False,writes=0,models=0,publication=False,academic_acceptance=None)
    stamp = key(data)
    current()
    store.put(stamp,data)
    valid(ui.artifact(stamp)==data,"lost_receipt")
    print("impact",stamp,trial,flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("checkpoint")
    args = cli.parse_args()
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("source-impact",False,
                     lambda check,store:run(check,store,args.checkpoint)))
