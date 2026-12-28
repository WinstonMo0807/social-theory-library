"""Private replay on verified STL material. In-memory transport only, never contact WeKnora."""
from collections import Counter, defaultdict
from pathlib import Path
from time import sleep
from uuid import UUID

from d2_discourse_plan import guarded, safe, sha, key, valid
from d2_ordered_wiki import sources, reopen
from d2_scholar_trial import limited, guides, ROUTES
from d2_work import SHA


def evidence(items,guide,access,check,current,budget,stats):
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.research import correction_chain as chain
    from catalog import models as m
    proofs=defaultdict(list)
    for row in guide.positions.values():
        proof=row["proof"]
        proofs[proof["edition"]].append(proof)
    verified,retired=set(),set()
    for n,item in enumerate(items,1):
        check()
        book=authorized_volume(item,access,check,raw_only=True)
        for ref in proofs[item["edition"]]:
            matches=book.verify(ref)
            stats["segments"]+=len(matches)
            verified.add(ref["id"])
        edits=m.PageTextRevision.objects.filter(asset__edition_id=item["edition"],
                applied_at__isnull=False).order_by("applied_at")
        for edit in edits:
            source=(UUID(item["work"]),UUID(item["edition"]),edit.asset_id,edit.document_revision_id)
            path=chain.documents(source,access)
            valid((str(path.asset),str(path.revision))==(item["asset"],item["rev"]) and
                  any(s.edit==edit.pk for s in path.steps),"different_history")
            retired.update(chain.adopted_holds(source,access,check))
            stats["adoptions"]+=1
            stats["longest_path"]=max(stats["longest_path"],len(path.steps))
        del book
        if n%4==0 or n==len(items):
            current()
            budget.measure(n,"verified")
            sleep(.25)
            if n%16==0 or n==len(items):
                print("checked editions",n,flush=True)
    valid(verified==guide.positions.keys(),"unverified_locations")
    stats.update(positions=len(verified),historical_keys=len(retired))
    return verified,retired


def run(check,store):
    from catalog.services.research import correction_chain,reading_updates
    from catalog.services.retrieval import reading_dependencies as rd, ordered_wiki, wiki_updates
    from tests.test_citation_changes import Journal,Native
    watch,budget=limited(store,check)
    _,_,_,items,access,active,stable=guides(watch,store)
    expected,perms,manifest,stages,preview,events,previous,fresh=sources(watch)
    valid(items==expected and access==perms,"different_access")
    def current():
        stable()
        fresh()

    guide=active["197"]
    index=rd.ReadingDependencies(guide,watch)
    stats=Counter(editions=len(items),units=len(index.originals))
    verified,retired=evidence(items,guide,access,watch,current,budget,stats)
    valid(previous<=retired and len(events)==stats["adoptions"],"not_all_adoptions")
    stats["actual_affected_units"]=len(index.impact(retired).pages)
    public,worksheets=set(),[]
    chosen=defaultdict(set)
    for item in items:
        if item["edition"] not in stages[-1][2]["books"]:
            continue
        current()
        records,history=reopen(item,access,manifest,stages,watch)
        if not history:
            stats["local_only"]+=sum(len(r["entries"]) for r in records)
            continue
        public.add(tuple(item[k] for k in ("edition","asset","rev")))
        worksheets.extend(history[-1])
        for row in records:
            for entry in row["entries"]:
                for p in entry["selected"]:
                    chosen[p["ref"]["id"]].add(entry["unit"]["id"])

    state=[1,retired]
    def new():
        current()
        return reading_updates.DraftUpdates(index,worksheets,public,lambda:tuple(state),watch)
    def witness(page):
        watch()
        return (not page.retrieval_eligible and not page.publication_eligible and
                set(page.originals)==index.originals[page.unit] and set(page.originals)<=verified and
                all(src in verified and dst in verified for _,src,dst in page.comparisons))
    def drain(task):
        current()
        task.sync()
        refreshed=set()
        while task.readings.pending:
            part=task.refresh(witness,watch,limit=4)
            valid(part and refreshed.isdisjoint(part),"repeated_work")
            refreshed.update(part)
        current()
        return refreshed

    batch=new()
    stats.update(public_units=len(batch.targets),worksheets=len(batch.pages))
    valid(len(batch.targets)+stats["local_only"]==len(index.originals) and
          drain(batch)==index.originals.keys(),"lost_units")
    targets={group:(Journal(),Native()) for group in batch.pages}
    def send(task):
        current()
        sent=dict(task.deliver(targets.__getitem__,watch,limit=1))
        current()
        return sent
    def reconcile(task):
        result={}
        while task.pending:
            sent=send(task)
            valid(sent and not result.keys() & sent.keys(),"stuck")
            result.update(sent)
        return result

    valid(set(reconcile(batch).values())=={"written"},"missing_initial")
    baseline={g:r.read()["content"] for g,(_,r) in targets.items()}
    # Select shared evidence independently of the route graph and of ranking outcomes.
    def expected_for(ref):
        return {uid for p in worksheets for uid in p.graph.affected([ref])}
    shared=sorted(chosen,key=lambda k:(-len(chosen[k]),k))
    dep=next(k for k in shared if len(chosen[k])>1 and expected_for(k)!=batch.targets.keys())
    expected=expected_for(dep)
    groups={batch.targets[u] for u in expected}
    valid(chosen[dep]<=expected and groups,"no_shared_original")
    state[:]=[2,retired|{dep}]
    batch.sync()
    valid(batch.pending==groups and not expected & batch.readings.pages.keys() and
          not batch.readings.pending & (batch.targets.keys()-expected),"missed_withdrawal")
    refreshed=drain(batch)
    valid(refreshed & batch.targets.keys()==expected,"wrong_rebuild")
    stats.update(shared_direct=len(chosen[dep]),simulated_affected=len(expected),
                 preserved_units=len(batch.targets)-len(expected),affected_sheets=len(groups))
    live=batch.readings.available(watch)
    visible={p["unit"] for group in live.paths.values() for p in group}
    valid(visible==index.originals.keys()-batch.readings.blocked.blocks,"stale_paths")
    # Lose the acknowledgement after the mock server committed a change. Reopen
    # every worksheet with its journal, never rely on the previous in-memory queue.
    first=min(groups)
    targets[first][1].interrupt=True
    try:
        send(batch)
    except TimeoutError:
        targets[first][1].interrupt=False
    else:
        raise ValueError("no_interruption")
    batch=new()
    drain(batch)
    results=reconcile(batch)
    valid(results[first]=="complete","lost_ack")
    for group,(journal,remote) in targets.items():
        original=batch.pages[group]
        valid(len(remote.rows)==1+int(group in groups) and journal.read(len(remote.rows),"verified")
              and remote.read()["content"]==original.render(state[1])["draft"]["content"],"retry_error")
        valid(all((body in remote.read()["content"])==(uid not in expected)
                  for uid,body in original.blocks.items()),"unrelated_statement_changed")
    stats["recovered"]=1
    state[:]=[3,retired]
    valid(drain(batch)==refreshed and set(reconcile(batch))==groups,"bad_restore")
    valid(all(r.read()["content"]==baseline[k] and len(r.rows)==1+2*int(k in groups)
              for k,(_,r) in targets.items()),"old_content_lost")
    # Index-only and nonpublic withdrawals must never rewrite a public-source draft.
    local=index.originals.keys()-batch.targets.keys()
    for n,ids in enumerate(({guide.generation},local,set()),4):
        state[:]=[n,retired|ids]
        drain(batch)
        valid(not batch.pending and not send(batch),"unrelated_write")
    current()
    budget.measure(len(items),"done")
    files=[Path(__file__),*[Path(m.__file__) for m in
           (correction_chain,reading_updates,rd,ordered_wiki,wiki_updates)]]
    receipt=dict(study="linked-worksheet-1",shelf=SHA,guide=ROUTES,preview=preview,events=key(events),
        files={p.name:sha(p) for p in files},counts=dict(stats),transport="memory",
        actual_publication=False,academic_judgment=None)
    stamp=key(receipt)
    store.put(stamp,receipt)
    valid(store.get(stamp)==receipt,"receipt")
    print(stamp,dict(stats),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("linked-worksheet",run))
