"""Verify arbitrary selections against current primary sources and every eligible direct use.

No prompt, ranking, passage text or reader data in the receipt. Never send to a model.
"""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from d2_four import summary
from scholar import current_routes
from scholar.edition_trial import StrictProbe, key, session, sha, valid


def points(proof):
    return {(s["page_number"],i) for s in proof["segments"] for i in range(s["start"],s["end"])}


def verify(book,question,reply,postings,view,graph,allowed,stats):
    from catalog.services.academic_wiki import page_link
    def pages(ref):
        return [page_link(dict(ref,segments=[s])) for s in ref["segments"]]
    valid(reply["selection"]==question and reply["return_pages"]==pages(question)
          and reply["academic_acceptance"] is None and reply["publication"] is False,"changed_selection")
    inquiry = points(question)
    found = set()
    for n,k in inquiry:
        if book.pages[n-1].text[k].strip():
            found.update(postings.get((n,k),()))
    valid(found==reply["matches"].keys(),"wrong_selection")
    for pid,hit in reply["matches"].items():
        proof = view.positions[pid]["proof"]
        target = points(proof)
        state = ("same_range" if inquiry==target else "contains_excerpt" if inquiry>target
                 else "inside_excerpt" if inquiry<target else "partial")
        valid(hit["relation"]==state and points(dict(segments=hit["overlap"]))==target&inquiry,
              "wrong_intersection")
        for s in hit["overlap"]:
            valid(book.evidence([(s["page_number"],s["start"],s["end"])])["segments"]==[s],"changed_segment")
    eligible = {uid for pid in found for uid,_ in graph.backlinks.get(pid,()) if uid in allowed}
    rows = reply["units"]
    valid(len(rows)==len(eligible) and {u["unit"] for u in rows}==eligible,"wrong_notes")
    seen = set()
    for unit in rows:
        uid = unit["unit"]
        link = graph.links[uid]
        valid(unit["state"]=="machine_draft" and unit["version"]==view.readings.pages[uid].version
              and unit["needs_scope"]==link.needs_scope and unit["revisit"]==link.needs_context
              and unit["evidence"]==[dict(excerpt=p,role=r,selected=p in found) for p,r in link.evidence],
              "changed_meaning")
        seen.update(p for p,_ in link.evidence)
    valid(seen==reply["originals"].keys()==reply["pages"].keys(),"leaked_quote")
    for pid,ref in reply["originals"].items():
        book.verify(ref)
        valid(ref==view.positions[pid]["proof"] and reply["pages"][pid]==pages(ref),"changed_original")
    stats.update(lookups=1,empty=int(not found),other_evidence=int(bool(seen-found)),
                 several_drafts=int(len(rows)>1),other_roles=int(any(not u["selected"] and
                 u["role"]!="supports" for r in rows for u in r["evidence"])))
    return found


def run(check,store,source):
    from django.contrib.auth import get_user_model
    from catalog.services import academic_reading as ar
    from catalog.services.research import selection_readings as service, result_readings, reading_candidates
    from catalog.services.retrieval import route_documents
    watch,budget = current_routes.limited(store,check)
    def code():
        return [sha(Path(p)) for p in (__file__,ar.__file__,service.__file__,result_readings.__file__,
                reading_candidates.__file__,route_documents.__file__,current_routes.__file__)]
    before = code()
    g,admin,items,access,view,current,identity,partition,_,graph = current_routes.prepare(
        watch,store,source,with_graph=True)
    valid(len(items)==58,"missing_edition")
    reader = get_user_model().objects.get(username="stl-test-reader",is_active=True)
    try:
        service.selection_links(reader,g,partition,graph,items[0],[],watch)
    except PermissionError:
        pass
    else:
        raise ValueError("reader_accepted")
    direct = {(p["unit"],pid) for pid,paths in view.paths.items() for p in paths if not p["edge"]}
    allowed = {uid for uid,ln in graph.links.items() if ln.evidence and
               all((uid,p) in direct for p,_ in ln.evidence)}
    proofs = defaultdict(set)
    uses = defaultdict(list)
    for uid in allowed:
        for pid,role in graph.links[uid].evidence:
            proofs[graph.links[uid].edition].add(pid)
            uses[pid].append((uid,role))
    stats = Counter(eligible=len(allowed),denied=1)
    elapsed,digests = [],[]
    for n,item in enumerate(items,1):
        current()
        book = ar.authorized_volume(item,access,watch,raw_only=True)
        ed = item["edition"]
        postings = defaultdict(set)
        requests = []
        for pid in sorted(proofs[ed]):
            watch()
            pos = view.positions[pid]
            ref = pos["proof"]
            book.verify(ref)
            for point in points(ref):
                postings[point].add(pid)
            cross = len({s["page_number"] for s in ref["segments"]})>1
            stats.update(excerpts=1,uses=len(uses[pid]),multi_use=int(len(uses[pid])>1),
                         multi_role=int(len({r for _,r in uses[pid]})>1),cross_page=int(cross),
                         no_whole_window=int(not pos["whole"]))
            requests.append(("full",ref,pid))
            occupied = sorted((i,j) for i,j in points(ref) if book.pages[i-1].text[j].strip())
            valid(occupied,"empty_source")
            if len(points(ref))>1:
                i,j = occupied[-1]
                requests.append(("part",book.evidence([(i,j,j+1)]),pid))
                stats.update(fragments=1,cross_page_fragments=int(cross))
        outside = next(((p.number,i) for p in book.pages for i,c in enumerate(p.text)
                        if c.strip() and (p.number,i) not in postings),None)
        valid(outside,"no_negative_control")
        i,j = outside
        requests.append(("outside",book.evidence([(i,j,j+1)]),None))
        stats.update(editions=1,with_links=int(bool(proofs[ed])))
        for start in range(0,len(requests),64):
            group = requests[start:start+64]
            begin = monotonic()
            requested = []
            read = service._read_pages
            def measured(scope,statuses,numbers,guard):
                valid(scope==item and not requested,"different_request")
                requested.append(len(numbers))
                return read(scope,statuses,numbers,guard)
            with patch.object(service,"_read_pages",measured):
                answers = service.selection_links(admin,g,partition,graph,item,[q for _,q,_ in group],watch)
            valid(len(requested)==1 and 0<requested[0]<=len(book.pages),"wrong_read")
            stats.update(batches=1,pages_requested=requested[0],volume_pages=len(book.pages))
            elapsed.append(round((monotonic()-begin)*1000,2))
            for (kind,q,pid),answer in zip(group,answers,strict=True):
                watch()
                matches = verify(book,q,answer,postings,view,graph,allowed,stats)
                if kind=="outside":
                    valid(not matches,"false_link")
                else:
                    valid(pid in matches and answer["matches"][pid]["relation"]==
                          ("same_range" if kind=="full" else "inside_excerpt"),"missed_reference")
            digests.append(key(answers))
            del answers
        del book,postings,requests
        if n%4==0:
            budget.measure(n,"selections")
            print("checked",n,stats["lookups"],flush=True)
    current()
    valid(stats["excerpts"]==len(uses) and stats["uses"]==sum(map(len,uses.values()))
          and stats["lookups"]==len(items)+len(uses)+stats["fragments"] and stats["empty"]==len(items)
          and code()==before and current_routes.fingerprint(view)==identity["routes"],"incomplete_check")
    record = dict(source=source,scope=key(identity),responses=key(digests),counts=dict(stats),code=before,
                  model_calls=0,published=False,academic_acceptance=None)
    stamp = key(record)
    store.put(stamp,record)
    valid(store.get(stamp)==record,"lost_receipt")
    print("selection",stamp,dict(stats),"batch_ms",summary(elapsed),flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("source")
    args = cli.parse_args()
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("selection-readings",False,
                     lambda check,store:run(check,store,args.source)))
