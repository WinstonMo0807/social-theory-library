"""58-volume local proof attachment, withdrawal simulation and exact readback. No publication or outbound inference."""
from collections import Counter,defaultdict
from pathlib import Path
import time

from d2_discourse_plan import guarded
from d2_prefix import safe
from d2_edition_codec import MANIFEST,plans
from d2_unseen import BASE,SHA,sha,shelf,valid


def load(entry,desk):
    return desk.artifact(entry["key"],entry["body"])


def run(check,store):
    import context_desk as desk
    import wording_desk
    from readonly import g
    from catalog.services.retrieval import edition_proofs as ep,edition_bundle as eb
    from catalog.services.retrieval.compiled_evidence import identity
    from catalog.services.retrieval.locators import current_source_locators
    from catalog.services.academic_reading import digest,authorized_volume
    from resource_cycle import inactive
    from d2_voice_cycle import resident
    from django.db import connection
    with connection.cursor() as c:
        c.execute("SHOW transaction_read_only")
        valid(c.fetchone()[0]=="on" and inactive() and not resident(check),"preflight")
    items,statuses,current=shelf(check)
    manifest=desk.artifact(MANIFEST)
    wording=desk.artifact(wording_desk.RECEIPT)
    wp=ep.wording
    code=[sha(Path(m.__file__)) for m in (ep,wp,wp.speech,wp.context_names)]
    valid(sha(Path(plans.__file__))==manifest["code"][0] and sha(Path(eb.__file__))==manifest["code"][1]
          and manifest["scope"]==wording["scope"]==SHA and wording["code"]==code[1:] and
          len(items)==len(manifest["books"])==len(wording["books"])==58,"inputs")
    elapsed=time.monotonic()
    counts=Counter()
    docs={}
    terms=defaultdict(set)
    roles=Counter()
    for i,item in enumerate(items):
        if i and not i%4:
            time.sleep(.42)
        current()
        ed=item["edition"]
        original=manifest["books"][ed]
        ref=wording["books"][ed]
        plan=load(original,desk)
        data=load(ref,desk)
        rows=data["rows"]
        book=authorized_volume(item,statuses,check,raw_only=True)
        def fresh():
            current()
            valid(data["source"]==book.source and data["state"]=="unreviewed" and
                  plans.snapshot(g,item)==plan["info"] and item["access"] in statuses,"source")
        key=digest(["proof-attachment-v1",original["body"],ref["body"],code])
        packet=store.step("proof-attachment",key,lambda:ep.compile_book(book,plan,rows,check),fresh)
        locations={}
        ids=sorted(packet["anchors"])
        for start in range(0,len(ids),64):
            check()
            batch=ids[start:start+64]
            visible=current_source_locators([{"anchor_id":k} for k in batch],[item["access"]])
            valid(set(batch)==set(visible),"stale locator")
            locations.update(visible)
        fresh()
        view=ep.Projection(packet,rows,book,locations,check)
        counts["books"]+=1
        counts["windows"]+=plan["info"]["expected"]
        counts["anchors"]+=len(locations)
        counts["proofs"]+=len(packet["proofs"])
        counts["roles"]+=sum(len(row["roles"]) for row in rows)
        counts["candidates"]+=len(rows)
        counts["linked_speech"]+=sum(bool(r["speech"] and r["term"]) for r in rows)
        counts["unique_proofs_recut"]+=len(view.lines)
        counts["all_uncovered"]+=not bool(view.rows)
        for label,p in packet["proofs"].items():
            if p["missing"]:
                counts["unresolved"]+=1
                for n,a,b in p["missing"]:
                    text=book.pages[n-1].text[a:b]
                    counts["gap_chars"]+=len(text)
                    counts["gap_nonspace"]+=sum(not v.isspace() for v in text)
                continue
            valid(label in view.lines,"unstable_attachment")
            counts["uses_several"]+=len(p["parts"])>1
            counts["cross_page"]+=len({n for n,a,b in p["spans"]})>1
        nodes=view.graph.collection(kind="wiki_block")
        counts["bound"]+=len(nodes)
        counts["visible_"+item["access"]]+=len(nodes)
        counts["empty_input"]+=not rows
        expected=defaultdict(set)
        for node in nodes:
            check()
            draft=view.draft(node["id"])
            valid(not draft["speaker_verified"] and not draft["retrieval_eligible"] and
                  not draft["publication_eligible"],"unreviewed")
            subject=view.rows[draft["focus"]]
            if subject["term"]:
                terms[subject["term"]].add(item["work"])
            counts["linked_speech_bound"]+=len(draft["sources"])>1
            roles.update(subject["roles"].keys())
            for uid,source in draft["sources"].items():
                for name,role in source["roles"].items():
                    valid(role["segments"]==book.verify(book.evidence(role["spans"])),"wrong_span")
                    for anchor,_,_ in role["parts"]:
                        expected[anchor].add(node["id"])
        valid(all(set(view.backlinks(k))==expected.get(k,set()) for k in ids),"reverse_index")
        if expected:
            target=max(sorted(expected),key=lambda k:len(expected[k]))
            impacted=expected[target]
            held=ep.Projection(packet,rows,book,locations,check,[target])
            missing=ep.Projection(packet,rows,book,{k:v for k,v in locations.items() if k!=target},check)
            before={v["id"] for v in nodes}
            after={v["id"] for v in held.graph.collection(kind="wiki_block")}
            valid(held.graph.nodes==missing.graph.nodes and before-after==impacted and after<=before and
                  all(held.draft(k)==view.draft(k) for k in after) and all(held.draft(k) is None for k in impacted),
                  "incorrect_invalidation")
            valid(not ep.Projection(packet,rows,book,locations,check,[item["rev"]]).graph.nodes,
                  "withdrawn_revision")
            restored=ep.Projection(packet,rows,book,locations,check)
            valid(restored.graph.nodes==view.graph.nodes,"failure_to_restore")
            counts["drills"]+=1
            counts["suppressed"]+=len(impacted)
            counts["unaffected"]+=len(after)
        fresh()
        pointer=dict(key=key,body=identity(packet))
        valid(load(pointer,desk)==packet,"readback")
        docs[ed]=pointer
        counts["bytes"]+=(BASE/"artifacts"/(key+".json")).stat().st_size
        if (i+1)%8==0:
            print("books",i+1,"drafts",counts["bound"],"gaps",counts["unresolved"],flush=True)
    counts["multi_work_spelling"]=sum(len(works)>1 for works in terms.values())
    valid(counts["candidates"]==1597+663 and counts["windows"]==150562 and
          counts["unique_proofs_recut"]+counts["unresolved"]==counts["proofs"],"totals")
    receipt=dict(state="internal_only",books=docs,wording=wording_desk.RECEIPT,edition=MANIFEST,scope=SHA,
                 code=code,counts=dict(counts),roles=dict(roles),model_calls=0,withdrawal="simulation")
    current()
    store.put(digest(receipt),receipt)
    valid(desk.artifact(digest(receipt))==receipt,"artifact")
    print(digest(receipt),dict(counts),round(time.monotonic()-elapsed,2),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("edition-proofs",run))
