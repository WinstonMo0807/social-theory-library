"""Open the held source coordinates only after all rankings are sealed. No semantic grades."""
from collections import Counter, defaultdict

from d2_unseen import BASE, ROOT, freeze, key, locked, pin, shelf, valid, canonical
from d2_four import blind, summary
from d2_inventory import collect


def contains(candidate,proof,*,same_page=False):
    segment, = proof["segments"]
    return (candidate["edition"] == proof["edition"] and candidate["revision"] == proof["rev"]
            and candidate["asset"] == proof["asset"] and
            any(p["page_number"] == segment["page_number"] and
                (same_page or p["start"] <= segment["start"] < segment["end"] <= p["end"])
                for p in candidate["segments"]))


def hits(record,target):
    ids,refs = record["ids"],record["refs"]
    primary,whole = target["passage"],target["line"]
    routes = {
        "A":(ids["s_sparse"]+ids["s_dense"]+ids["s_contextual"],ids["S_pool"]),
        "B":(ids["original"]+ids["dense"],ids["native"]),
        "C":(ids["patched"]+ids["dense"],ids["W_pool"]),
        "D":(ids["patched"]+ids["dense"]+record["entered"],ids["D_pool"]),
    }
    def any_hit(documents,ref=primary,same=False):
        return any(contains(refs[d],ref,same_page=same) for d in documents)
    result = {}
    for arm,(raw,pool) in routes.items():
        ranked = record["arms"][arm]
        rank = next((j for j,d in enumerate(ranked,1) if contains(refs[d],primary)),None)
        result[arm] = dict(raw=any_hit(raw),pool=any_hit(pool),first=rank == 1,
            top3=rank is not None and rank<=3,top20=rank is not None,whole=any_hit(ranked,whole),
            page=any_hit(ranked,primary,True))
    return result


def score(check,data,seal,results_sha):
    items,access,scope = shelf(check)
    from readonly import g
    from catalog.services.academic_reading import authorized_volume
    from theory_jobs import Archive
    from matched_shelf import verified
    from research_tasks import documents
    results = locked("results.json",results_sha)
    queries = locked("queries.json",data["questions"])
    entries = results["entries"]
    valid(len(entries) == 24 and set(entries) == set(queries) and results["seal"] == seal,"incomplete")
    allowed = {i["edition"]:i for i in items}
    queue = []
    times = defaultdict(list)
    stats = Counter()
    with Archive(BASE/"artifacts") as store:
        for i,(qid,(handle,stamp)) in enumerate(entries.items()):
            scope()
            r = store.get(handle)
            valid(key(r) == stamp and r["query"] == qid and r["seal"] == seal,"changed result")
            union = set(k for branch in r["arms"].values() for k in branch)
            valid(verified(g,union,access,allowed,check) == {d:r["refs"][d] for d in union},"stale")
            queue.append(blind(dict(r,key=qid),results_sha))
            stats["embedding_tokens"] += r["tokens"]
            stats["results_verified"] += len(union)
            stats["warnings"] += sum(len(v) for v in r["warnings"].values())
            for metric,value in dict(r["times"],embedding=r["embedding_ms"]).items():
                if type(value) in (float,int):
                    times[metric].append(value)
    masked = freeze(ROOT/"review.json",queue)
    scope()
    plan = locked("plan.json",data["plan"])
    pairs = locked("pairs.json",data["pairs"])
    origins = locked("origins.json",plan["answers"])
    valid(len(pairs)==12 and set(origins)==set(pairs) and
          {p[m] for p in pairs.values() for m in ("quote","question")} == set(entries),"pairs")
    _,inventory = collect(items,g,access,{p["quote"]:queries[p["quote"]] for p in pairs.values()},check)
    counts = {m:{a:Counter() for a in "ABCD"} for m in ("quote","question")}
    delta = {a:Counter() for a in "ABCD"}
    details = {}
    with Archive(BASE/"artifacts") as store:
        for uid,origin in origins.items():
            scope()
            pair = pairs[uid]
            item = allowed[origin["line"]["edition"]]
            book = authorized_volume(item,access,check,raw_only=True)
            sentence, = book.verify(origin["line"])
            phrase, = book.verify(origin["passage"])
            valid(queries[pair["quote"]] == phrase and phrase in sentence,"quote drift")
            literal = inventory["hits"][pair["quote"]]
            valid(origin["passage"] in literal,"lost exhaustive result")
            stats["unique_quote"] += len(literal)==1
            q = canonical(queries[pair["question"]])
            stats["query_contains_quote"] += phrase in q
            stats["shares_eight"] += any(q[i:i+8] in canonical(sentence) for i in range(len(q)-7))
            docs = documents(g,item).filter(text__contains=phrase).values_list("pk",flat=True)
            refs = verified(g,[str(d) for d in docs],access,allowed,check)
            for prop in ("passage","line"):
                stats["indexed_"+prop] += any(contains(v,origin[prop]) for v in refs.values())
            facts = {}
            for mode in counts:
                handle,stamp = entries[pair[mode]]
                result = store.get(handle)
                valid(key(result) == stamp,"changed result")
                facts[mode] = hits(result,origin)
                for arm,row in facts[mode].items():
                    counts[mode][arm].update(row)
            for arm in delta:
                x,y = (facts[m][arm]["top20"] for m in ("quote","question"))
                delta[arm]["both" if x and y else "only_quote" if x else "only_question" if y else "neither"] += 1
            details[uid] = dict(facts,category=origin["kind"])
    scope()
    valid(data["code"] == pin(check),"changed code")
    timing = {k:summary(v) for k,v in times.items()}
    out = dict(seal=seal,results=results_sha,review=masked,counts=counts,discordance=delta,
               timings=timing,stats=stats,details=details,human_grades=None)
    print("paired diagnosis",freeze(ROOT/"scores.json",out),dict(stats),timing)
    for mode,rows in counts.items():
        for arm,row in rows.items():
            print(mode,arm,dict(row))
    print("paired",delta)
