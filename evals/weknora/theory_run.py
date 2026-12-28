"""One resumable authoring pass inside an already authenticated, read-only STL job.

This module does not acquire credentials, start services, or publish drafts.
Only a private archive and an already authorized catalogue snapshot may be supplied.
The caller owns the outer Mac pressure monitor. No queries or evaluation labels here.
"""
from pathlib import Path
import time

from catalog.services import discovery_projection as dp
from catalog.services.retrieval import theory_compiler as tc
from catalog.services.retrieval.theory_graph import TheoryGraph
from catalog.services.retrieval.weknora import require
from theory_jobs import Archive, check_scope, draft, packet, responsibilities, verify_cards
from theory_export import export
from theory_local import Local
from pressure_guard import mac_level


def run_pass(generation, statuses, items, shelf, directory, dictionary, guard, observe, *,
             max_new_pages=1, withdrawn=(), cached_model=None, previous_desk=None):
    """Bound new work per invocation, reusing completed jobs across batches.

    cached_model pins a *replay*, which may not contact any model even on a miss.
    The runner does not replace a previously installed desk snapshot.
    """
    guard()
    require(items and 0<=max_new_pages<=58 and len(items)==len(shelf))
    check_scope(generation,statuses,items)
    index=dp.verify_generation_index(generation)
    scope={item["edition"]:item["revision"] for item in items}
    require(len(scope)==len(items) and scope=={b["edition"]:b["revision"] for b in shelf})
    require(all(item["kw"]==item["vec"] and item["access"] in ("public","registered") for item in items))
    withdrawn=set(withdrawn)
    visible={k:v for k,v in scope.items() if k not in withdrawn}
    packets,pages=[],[]
    model=words=None
    new_pages=0

    def current():
        guard()
        check_scope(generation,statuses,items)
        require(dp.verify_generation_index(generation)==index)

    with Archive(directory) as archive:
        existing_pairs=None
        if withdrawn:
            # Withdrawal is subtractive. Never fill freed review slots with new
            # comparisons in a withdrawal pass. A new release may discover pairs.
            existing_pairs=set()
            if previous_desk:
                previous=archive.get(previous_desk)
                require(previous and tc.identity(["desk",tc.VERSION,previous])==previous_desk
                        and previous["generation"]==str(generation.pk))
                existing_pairs={b["id"] for b in previous["blocks"] if b["depends"]}
        def ready():
            guard()
            if (archive.root/"PAUSE").exists():
                raise InterruptedError("operator hold")

        for item in items:
            if item["edition"] not in visible:
                continue
            ready()
            current()
            authors=responsibilities(item)
            scan_key=tc.identity(["scan",tc.VERSION,str(generation.pk),item,authors])
            if archive.get(scan_key) is None:
                require(cached_model is None)
                if words is None:
                    words=tc.vocabulary(Path(dictionary))
            def scan():
                result=packet(generation,item,statuses,authors,words,ready)
                current()
                return result
            source=archive.step("extract",scan_key,scan,ready)
            require(source["edition"]==item and source["authors"]==authors
                    and source["counts"]["read"]==item["kw"])
            verify_cards([source],statuses,ready)
            packets.append(source)
            if cached_model is None and model is None:
                model=Local(ready,observe)
            model_id=cached_model if cached_model is not None else model.digest
            key=tc.identity(["wiki",tc.VERSION,tc.identity(source),model_id,tc.PROMPT])
            if archive.get(key) is None:
                require(cached_model is None)
                if new_pages>=max_new_pages:
                    return dict(status="pending",completed=len(pages),generated=new_pages)
                if not new_pages:
                    levels=[]
                    for _ in range(5):
                        ready()
                        levels.append(mac_level())
                        time.sleep(1)
                    if levels.count(1)<2 or set(levels)-{1,2}:
                        raise InterruptedError("insufficient headroom")
                new_pages+=1
            def make_page():
                current()
                page=draft(source,model,ready,
                           lambda error,n:archive.event("wiki",key,"retry",error=error,attempt=n))
                current()
                verify_cards([source],statuses,ready,depth=8)
                return page
            page=archive.step("wiki",key,make_page,ready)
            require(page["source"]==tc.identity(source) and page["model"]==model_id)
            pages.append(page)
        current()
        graph=TheoryGraph(packets,pages,visible,withdrawn)
        desk,wiki=export(graph,[b for b in shelf if b["edition"] in visible],generation.pk,existing_pairs=existing_pairs)
        current()
        payloads={"relations":graph.export(),"desk":desk,"wiki":wiki}
        keys={}
        for kind,value in payloads.items():
            ready()
            key=tc.identity([kind,tc.VERSION,value])
            require(archive.step(kind,key,lambda:value,ready)==value)
            keys[kind]=key
        current()
        return dict(status="machine_draft",completed=len(pages),generated=new_pages,keys=keys)
