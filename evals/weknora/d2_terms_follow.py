"""Post-seal controls. Never change a rank and never reveal the paired explicit prompts."""
from collections import defaultdict, Counter
from types import SimpleNamespace

from d2_terms_matrix import FOLDER, locked, key, valid, freeze, safe
from d2_terms_sample import guarded, shelf, BASE, SHA
from d2_unseen_score import contains

SCORES="ab54fc4620845ef854965ac3dfce1062ee717c182b2f9878d923d86181e0279c"
READINGS="15f5e64448782699a9d71f7d886b0e9d6a16de49ac01ca69f01fb56a7bc9e59c"


def run(check,store):
    from catalog.services.academic_reading import authorized_volume, digest
    from catalog.services.retrieval import term_navigation as nav
    import context_desk as ctx
    items,access,current=shelf(check)
    allowed={v["edition"]:v for v in items}
    stamps={k:v["revision"] for k,v in allowed.items()}
    stats=Counter()
    score=locked(FOLDER/"scores.json",SCORES)
    seal=locked(FOLDER/"seal-v2.json",score["seal"])
    results=locked(FOLDER/"results.json",score["results"])
    origins=locked(FOLDER/"origins.json",locked(FOLDER/"plan.json",seal["plan"])["answers"])
    pairs=locked(FOLDER/"pairs.json",seal["pairs"])
    queries=locked(FOLDER/"queries.json",seal["questions"])
    cards=locked(FOLDER/"review.json",score["review"])
    hidden={p["implicit"] for p in pairs.values()}
    prompts={qid:queries[qid] for qid in hidden}
    queue=[r for r in cards if r["question"] in hidden]
    ids=[c["id"] for q in queue for c in q["candidates"]]
    valid(len(prompts)==len(queue)==12 and len(ids)==len(set(ids)),"candidate collision")
    stats.update(prompts=len(prompts),candidates=len(ids))
    targets={}
    for uid,pair in pairs.items():
        source=origins[uid]
        targets[source["passage"]["id"]]=(source,pair["explicit"])
        for mode in ["implicit","explicit"]:
            handle,sig=results["entries"][pair[mode]]
            record=store.get(handle)
            valid(key(record)==sig and record["query"]==pair[mode],"changed result")
            if mode=="implicit":
                valid(not record["extra"]["added"],"implicit has supplementary ids")
    wording=ctx.artifact(ctx.WORDING)
    notes=ctx.artifact(READINGS)
    valid(notes["scope"]==wording["scope"]==SHA and notes["naming"]==ctx.WORDING,"stale")
    sources=defaultdict(set)
    named=defaultdict(set)
    parts={}
    for ed in sorted(allowed):
        check()
        pointer=wording["books"][ed]
        parts[ed]=ctx.artifact(pointer["key"],pointer["body"])
        for n,_,_,hits in parts[ed]["pages"]:
            for a,b,x,y,term,mid,tid in hits:
                sources[term].add(allowed[ed]["work"])
                named[term].add((ed,n,a,b))
    multiple={k for k,v in sources.items() if len(v)>1}
    valid(len(multiple)==42,"shared")
    terms={}
    ordinary={}
    for ed,item in sorted(allowed.items()):
        current()
        pointer=notes["books"][ed]
        readings=ctx.artifact(pointer["key"],pointer["body"])
        book=authorized_volume(item,access,check,raw_only=True)
        valid(parts[ed]["source"]==readings["source"]==book.source,"snapshot")
        for block in readings["rows"]:
            target=targets.get(block["origin"])
            if not target:
                continue
            source,qid=target
            for proof in source.values():
                book.verify(proof)
            handle,_=results["entries"][qid]
            result=store.get(handle)
            direct=result["extra"]
            if source["passage"]["id"] not in direct["proofs"].values():
                continue
            stats["bound"]+=1
            doc=next(k for k,v in direct["proofs"].items() if v==block["origin"])
            stats["ranked_whole"]+=contains(result["refs"][doc],source["line"])
            uid,coords=block["roles"]["context"]
            ref=book.evidence(coords)
            valid(ref["id"]==uid and book.verify(ref),"context")
            stats["reading_whole"]+=contains(dict(ref,revision=ref["rev"]),source["line"])
        for n,uid,checksum,hits in parts[ed]["pages"]:
            p=book.pages[n-1]
            page=SimpleNamespace(pk=p.key,page_number=n,document_revision_id=item["rev"],
                                 text=p.text,content_hash=p.checksum)
            for hit in hits:
                if hit[4] not in multiple:
                    continue
                raw=p.text[hit[2]:hit[3]]
                valid(terms.setdefault(hit[4],raw)==raw and
                      nav.bind((item,n,uid,checksum,hit,raw),page)==p.text[hit[0]:hit[1]],"spelling")
        p=wording["books"][ed]
        posted=ctx.artifact(p["uses"],p["positions"])
        valid(posted["state"]=="spelling_only","wrong postings")
        for term in sorted((multiple & posted["hits"].keys())-ordinary.keys()):
            for n,a,b in sorted(posted["hits"][term]):
                if any(e==ed and i==n and x<b and a<y for e,i,x,y in named[term]):
                    continue
                proof=book.evidence([(n,a,b)])
                word,=book.verify(proof)
                valid(digest(word)==term,"changed plain use")
                ordinary[term]=[ed,n,a,b]
                break
    for term,word in sorted(terms.items()):
        current()
        def lookup(selected):
            def read(ed):
                valid(ed in selected,"scope escape")
                return parts[ed]
            return [(v["edition"],n,hit[0],hit[1]) for v,n,_,_,hit,_ in
                    nav.frames("“"+word+"”",selected,read,check)]
        all_hits=lookup(allowed)
        valid(set(all_hits)==named[term] and len(all_hits)==len(named[term]),"lost occurrence")
        eds=list(dict.fromkeys(row[0] for row in all_hits))
        second=next(e for e in eds if allowed[e]["work"]!=allowed[eds[0]]["work"])
        for selected in ([eds[0]],[eds[0],second]):
            valid(lookup({ed:allowed[ed] for ed in selected})==[r for r in all_hits if r[0] in selected],
                  "range")
            stats["scoped"]+=1
        stats.update(forms=1,positions=len(all_hits),first_four=len(all_hits[:4]),
                     works=len(sources[term]),works_in_four=len({allowed[r[0]]["work"] for r in all_hits[:4]}))
        if term in ordinary:
            ed,n,a,b=ordinary[term]
            valid(not any(e==ed and i==n and x<b and a<y for e,i,x,y in all_hits),"ordinary mislabeled")
            stats["non_naming"]+=1
    current()
    receipt=freeze(BASE/"terms-review-1.json",dict(scope=stamps,prompts=prompts,items=queue))
    print("follow",freeze(FOLDER/"follow.json",dict(scores=SCORES,reading=READINGS,review=receipt,
          stats=stats,human_grades=None)),dict(stats),"review",receipt)


if __name__=="__main__":
    safe(lambda:guarded("term-follow",run))
