"""Reconcile explicit speaking positions with frozen, typed Wiki mentions and live pages."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from d2_work import BASE, TrialGuard, desk, shelf
from d2_verify import SNAPSHOTS
from deep_read import SHA


def edition(book, guide, wiki, entries, check):
    from catalog.services.academic_links import ResearchLinks
    from catalog.services.academic_reading import digest, ensure
    from catalog.services.retrieval import scholarly_context as ctx, speech_evidence as speech
    ensure(guide["snapshot"] == wiki["snapshot"] and guide["protocol"] == ctx.PROTOCOL
           and book.source["edition"] == wiki["edition"] and book.source["revision"] == wiki["revision"]
           and all(guide["source"][k] == v for k,v in book.source.items()), "inconsistent_edition")
    mentioned = defaultdict(list)
    for n, uid, checksum, row in ctx.browse(guide["pages"], "term", None, check):
        page = book.pages[n-1]
        ensure((page.key,page.checksum)==(uid,checksum), "wrong_revision_page")
        for key, a, b in row[3]:
            if entries[key]["kind"] == "person":
                mentioned[n,row[0]].append(key)
    links = {v["id"] for entry in wiki["entries"] if entry["kind"]=="person" for v in entry["locations"]}
    nodes, proofs = [], set()
    stats=Counter()
    for page in book.pages:
        if page.number % 16 == 1:
            check()
        for sent in ctx.sentence_rows([(page.number,page.text)],max_chars=340):
            stats["sentences"] += 1
            keys = mentioned.get((page.number,sent.start), ())
            people = [entries[k]["term"] for k in keys]
            if not (keys or speech.EDITOR.match(sent.text) or speech.FIRST.search(sent.text)):
                continue
            source = book.evidence([(page.number,sent.start,sent.end)])
            for result in speech.inspect(book,source,people):
                labels = result["evidence"]
                refs = {k:v["id"] for k,v in labels.items()}
                matches = sorted({digest(["mention",refs["speaker"],key]) for key in keys} & links)
                # A typed mention is an optional navigation link, never automatic identification.
                statuses = result["flags"] + (["ambiguous_name"] if len(matches)>1 else [])
                proof_ids = list(dict.fromkeys([source["id"],*refs.values()]))
                proofs.update(proof_ids)
                speech_node = dict(kind="speech_location",id=result["id"],state="machine_candidate",
                                   refs=proof_ids,parents=[],page=page.number,range=[sent.start,sent.end],
                                   spans={k:[r["segments"][0]["start"],r["segments"][0]["end"],r["id"]]
                                          for k,r in labels.items()},
                                   hints=[result["voice_hint"],result["mode_hint"]],mentions=matches,
                                   flags=statuses)
                note = dict(kind="speech_note",state="machine_draft",refs=proof_ids,
                            parents=[result["id"]],review_required=True)
                nodes.extend([speech_node,dict(note,id=digest(note))])
                stats.update(positions=1,mention_linked=int(bool(matches)),reaction=int("reaction" in labels),
                             negative=int("negative" in labels),ambiguous=int(bool(statuses)))
                stats[result["mode_hint"]] += 1
    graph=ResearchLinks(nodes,proofs)
    ensure(len(nodes)==len(graph.nodes)==2*stats["positions"], "duplicate_block")
    held=set()
    for node in graph.collection(kind="speech_location"):
        held.add(node["spans"]["speaker"][2])
        ensure(len(graph.affected([node["spans"]["proposition"][2]]))>=2,"disconnected_proposition")
    if held:
        ensure(not ResearchLinks(nodes,proofs,withdrawn=held).nodes and
               ResearchLinks(nodes,proofs).nodes==graph.nodes,"invalidation")
        stats["withdrawal"] = 1
    return dict(edition=book.source["edition"],revision=book.source["revision"],counts=dict(stats),
                nodes=nodes,approved=False)


def run(check):
    items, access, scope=shelf(check)
    import context_desk
    from theory_jobs import Archive
    from catalog.services.academic_links import MentionIndex, vocabulary
    from catalog.services.academic_reading import authorized_volume,digest,ensure
    from catalog.services.retrieval import speech_evidence as speech
    start=time.monotonic()
    manifest=context_desk.artifact(context_desk.MANIFEST)
    works={item["work"] for item in items}
    index=MentionIndex(vocabulary(works))
    links=context_desk.artifact(SNAPSHOTS["links"])
    ensure(links["lexicon"]==manifest["lexicon"]==index.fingerprint and
           links["scope"]==manifest["scope"]==SHA,"changed_lexicon")
    code=[sha256(Path(p).read_bytes()).hexdigest() for p in (speech.__file__, __file__)]
    totals=Counter()
    results=[]
    with Archive(BASE/"artifacts") as store:
        for i,item in enumerate(items):
            scope()
            if i and i%4==0:
                ensure(MentionIndex(vocabulary(works)).fingerprint==index.fingerprint,"lexicon_drift")
                time.sleep(.4)
            source=manifest["books"][item["edition"]]
            book=authorized_volume(item,access,check,raw_only=True)
            guide=context_desk.artifact(source["key"],source["body"])
            wiki=context_desk.artifact(links["keys"][i])
            result=edition(book,guide,wiki,index.entries,check)
            scope()
            key=digest(result)
            store.put(key,result)
            results.append(key)
            totals.update(result["counts"])
            if i%8==7:
                print("checked",i+1,"frames",totals["positions"],flush=True)
        scope()
        ensure(totals["sentences"]==manifest["counts"]["sentences"] and
               MentionIndex(vocabulary(works)).fingerprint==index.fingerprint,"changed_inputs")
        record=dict(code=code,books=results,scope=SHA,guide=context_desk.MANIFEST,
                    links=SNAPSHOTS["links"],counts=dict(totals),model_calls=0,judgments=None)
        key=digest(record)
        store.put(key,record)
        size=sum((BASE/"artifacts"/(k+".json")).stat().st_size for k in [key,*results])
        scope()
    return dict(receipt=key,counts=totals,seconds=round(time.monotonic()-start,2),bytes=size)


if __name__=="__main__":
    os.umask(0o077)
    desk.verify_directory(BASE)
    try:
        with TrialGuard(BASE,"speech-evidence") as guard:
            def check():
                guard.check()
                if desk.request(BASE)!="release":
                    raise InterruptedError("operator")
            result=run(check)
        print(json.dumps(result,ensure_ascii=False))
    except InterruptedError:
        raise SystemExit(42)
