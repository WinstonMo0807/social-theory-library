"""Deterministic known-location tests on one complete public edition, never semantic gold."""
from collections import Counter, defaultdict
import json
import math
import time
from urllib.parse import urlsplit

import httpx
from django.conf import settings

from catalog.services.discovery_inference import embed_texts
from catalog.services.discovery_projection import (active_generation, meili, verify_generation_index,
                                                   validate_discovery_results)
from catalog.services.retrieval import weknora as wk
from catalog.services.retrieval.locators import attach_locators, current_source_locators


def select(sources):
    """Freeze 16 regular and 4 rebased anchors by page order, before querying."""
    groups = defaultdict(list)
    for key, (source, text) in sources.items():
        value, offsets = wk.manual_projection(text)
        if len(value) < 36:
            continue
        middle = len(value)//2
        probe = value[middle-9:middle+9]
        if sum(c.isalnum() for c in probe) < 10:
            continue
        first = source.segments[0]
        groups[bool(offsets)].append((first["page_number"],first["start"],key,probe))
    result = []
    for rebased, count in [(False,16),(True,4)]:
        candidates = sorted(groups[rebased])
        wk.require(len(candidates) >= count)
        result.extend((candidates[i*len(candidates)//count][2:]) for i in range(count))
    wk.require(len({q for _,q in result}) == len(result))
    return result


def prepare(generation, scopes, receipt):
    for url in (settings.MEILISEARCH_URL, settings.DISCOVERY_INFERENCE_URL):
        wk.require(urlsplit(url).hostname in ("127.0.0.1","localhost","::1"))
    wk.require(active_generation() == generation and len(scopes) == 1)
    verify_generation_index(generation)
    staged = {k:r["source"] for k,r in receipt["bindings"].items()}
    sources = wk.preflight_sources(generation,scopes,["public"],{},staged)
    wk.require(set(sources) == set(staged))
    return sources, wk.bind(sources,receipt,generation)


def vectors(probes, generation, guard):
    answers = {}
    tokens = 0
    for i in range(0,len(probes),4):
        guard()
        batch = probes[i:i+4]
        result = embed_texts([q for k,q in batch], kind="query", background=True,
                             expected_artifact=generation.config_snapshot["embedding_artifact"],
                             expected_dimensions=384)
        tokens += sum(result["token_counts"])
        answers.update({k:v for (k,q),v in zip(batch,result["vectors"],strict=True)})
    return answers,tokens


def validate_refs(refs, sources):
    wk.require(len(refs) == len({r["id"] for r in refs}))
    wk.require(all(r["id"] in sources and r["source_revision"] == sources[r["id"]][0].source_revision
                   for r in refs))
    if not refs:
        return
    hydrated = attach_locators(validate_discovery_results("passages",refs,["public"]))
    live = current_source_locators(hydrated,["public"])
    wk.require({r["id"] for r in refs} == {str(r["id"]) for r in hydrated})
    for row in hydrated:
        source, text = sources[str(row["id"])]
        loc = live[row["anchor_id"]]
        wk.require(row["anchor_id"] == source.anchor and loc["content_hash"] == source.anchor_hash
                   and loc["document_revision_id"] == source.revision and loc["edition_id"] == source.edition
                   and loc["exact"] == text == row["text"])


def wk_results(response, bindings):
    refs = []
    if response["data"] is None:
        return None
    wk.require(isinstance(response["data"],list))
    for hit in response["data"]:
        wk.require(hit["knowledge_id"] in bindings)
        binding = bindings[hit["knowledge_id"]]
        wk.verify_chunk(hit,binding)
        source = binding["source"]
        refs.append({"id":source["document"], "source_revision":source["source_revision"]})
    return refs


def summarize(records):
    groups = defaultdict(list)
    for item in records:
        groups[item["route"]].append(item)
    result = {}
    for route, rows in groups.items():
        times = sorted(r["ms"] for r in rows)
        ranks = [r["rank"] for r in rows]
        result[route] = dict(n=len(rows), verified_hits=sum(r["verified"] for r in rows),
            status=dict(Counter(r["status"] for r in rows)), first=ranks.count(1),
            top3=sum(0<r<=3 for r in ranks), top10=sum(0<r<=10 for r in ranks),
            top20=None if route == "wk_rerank" else sum(0<r<=20 for r in ranks),
            p50_ms=times[math.ceil(.5*len(rows))-1],
            p95_ms=times[math.ceil(.95*len(rows))-1])
    return result


def paired_hits(records, left, right, cutoff):
    """Compare the same frozen probes at a common cutoff, counting misses on both sides."""
    wk.require(left != right and 0 < cutoff <= (10 if "wk_rerank" in (left,right) else 20))
    sides = {left:{}, right:{}}
    for row in records:
        if row["route"] not in sides:
            continue
        side = sides[row["route"]]
        wk.require(row["status"] == "ok" and row["ordinal"] not in side
                   and 0 <= row["rank"] <= row["verified"])
        side[row["ordinal"]] = 0 < row["rank"] <= cutoff
    a,b = sides[left],sides[right]
    wk.require(a and a.keys() == b.keys())
    return dict(left=left,right=right,cutoff=cutoff,n=len(a),
                both=sum(a[i] and b[i] for i in a),
                left_only=sum(a[i] and not b[i] for i in a),
                right_only=sum(b[i] and not a[i] for i in a),
                neither=sum(not a[i] and not b[i] for i in a))


def compare(client, generation, scopes, receipt, probes, vector_map, output, guard, *,
            routes, rerank_model=None):
    """Query a single index at a time. Use one vector across all precomputed paths.

    Only counts, ordinal indices and duration are saved. HTTP success with null
    results or a skipped rerank must never become a successful comparison.
    """
    sources,bindings = prepare(generation,scopes,receipt)
    wk.require(receipt["kb"] == client.kb and select(sources) == probes)
    raw = f"knowledge-bases/{client.kb}/hybrid-search"
    endpoint = f"/indexes/{generation.uid}/search"
    base = dict(filter=['channel = "passages"','access_status = "public"',
                        "scope_token IN "+json.dumps(scopes)],limit=20,
                attributesToRetrieve=["id","source_revision"])
    records = []
    for name in routes:
        for i,(target,q) in enumerate(probes):
            guard()
            wk.require(active_generation() == generation)
            vector = vector_map[target]
            params = dict(query_text=q,knowledge_ids=list(bindings),match_count=20)
            status = "ok"
            refs = []
            response = None
            started = time.monotonic()
            try:
                if name == "stl_keyword":
                    refs = meili("POST",endpoint,dict(base,q=q,attributesToSearchOn=["normalized_text"]))["hits"]
                elif name == "stl_vector":
                    refs = meili("POST",endpoint,dict(base,q="",vector=vector,
                        hybrid=dict(embedder="discovery",semanticRatio=1.0)))["hits"]
                elif name == "wk_full":
                    response = client.request("POST","knowledge-search",json=dict(
                        query=q,knowledge_ids=list(bindings),match_count=20, keyword_threshold=0,
                        vector_threshold=0,rerank={"enabled":False}))
                else:
                    wk.require(name in ("wk_keyword","wk_vector","wk_hybrid","wk_rerank"))
                    if name != "wk_keyword":
                        params["query_embedding"] = vector
                    if name == "wk_keyword":
                        params["disable_vector_match"] = True
                    if name == "wk_vector":
                        params["disable_keywords_match"] = True
                    if name == "wk_rerank":
                        wk.require(rerank_model)
                        params["rerank"] = dict(model_id=rerank_model,enabled=True,top_k=10,threshold=-100)
                    response = client.request("POST",raw,json=params)
            except httpx.TimeoutException:
                status = "timeout"
            ms = round(1000*(time.monotonic()-started),2)
            if response is not None:
                refs = wk_results(response,bindings)
                if refs is None:
                    status,refs = "null",[]
                diag = (response.get("meta") or {}).get("rerank") or {}
                if name == "wk_rerank":
                    if not diag.get("applied"):
                        status = "rerank_not_applied"
                    else:
                        wk.require(diag["model_id"] == rerank_model)
                if name == "wk_full":
                    wk.require(not diag.get("applied"))
            if status == "ok" and not refs:
                status = "empty"
            wk.require(len(refs) <= 20)
            validate_refs(refs,sources)
            ids = [str(r["id"]) for r in refs]
            row = dict(route=name,ordinal=i,status=status,verified=len(ids),ms=ms,
                       rank=(ids.index(target)+1 if status == "ok" and target in ids else 0))
            with output.open("a") as f:
                print(json.dumps(row),file=f)
            records.append(row)
            time.sleep(.16)
            if status == "timeout":
                guard()
                raise TimeoutError("stop after timeout")
    wk.require(prepare(generation,scopes,receipt)[0] == sources)
    return summarize(records)


def vector_membership(client, generation, scopes, receipt, vector, guard):
    """Prove all bound chunks can return via vector-only recall. No quality inference."""
    sources, bindings = prepare(generation,scopes,receipt)
    wk.require(receipt["kb"] == client.kb)
    found = set()
    counts = Counter()
    ordered = sorted(bindings)
    for i in range(0,len(ordered),20):
        guard()
        subset = {k:bindings[k] for k in ordered[i:i+20]}
        expected = {v["source"]["document"] for v in subset.values()}
        refs = client.search("",subset,len(subset),mode="vector",vector=vector)
        validate_refs(refs,sources)
        ids = {x["id"] for x in refs}
        wk.require(ids <= expected and not ids.intersection(found))
        found.update(ids)
        counts["requests"] += 1
        counts["partial"] += int(ids != expected)
        time.sleep(.12)
    wk.require(prepare(generation,scopes,receipt)[0] == sources)
    return dict(requests=counts["requests"],partial=counts["partial"],expected=len(sources),
                verified=len(found),missing=len(set(sources)-found))


def scope_contrast(client, generation, scopes, receipt, baseline, probes, vector_map, guard):
    """Use old public samples as exclusion controls. Never silently widen an edition."""
    sources, bindings = prepare(generation,scopes,receipt)
    wk.require(client.kb == receipt["kb"] == baseline["kb"])
    old = baseline["bindings"]
    old_scopes = sorted({b["source"]["scope"] for b in old.values()})
    old_sources = wk.approved(generation,old_scopes,["public"],{},sample=list(old))
    old_bindings = wk.bind(old_sources,baseline,generation)
    wk.require(not set(bindings).intersection(old_bindings))
    groups = defaultdict(dict)
    for k,v in old_bindings.items():
        groups[v["source"]["edition"]][k] = v
    wk.require(len(groups) >= 2 and set(groups).isdisjoint({s.edition for s,t in sources.values()}))
    a,b = list(groups.values())[:2]
    counts = defaultdict(Counter)
    for target,q in probes[::5]:
        for label,allowed in (("only_sample_a",a),("only_samples_a_b",{**a,**b}),
                              ("edition_and_sample_a",{**bindings,**a})):
            for mode in ("vector","hybrid"):
                guard()
                limit = min(20,len(allowed))
                refs = client.search(q,allowed,limit,mode=mode,vector=vector_map[target])
                ids = {r["id"] for r in refs}
                permitted = {item["source"]["document"] for item in allowed.values()}
                wk.require(ids and ids <= permitted)
                if label.startswith("only"):
                    wk.require(ids == permitted and target not in ids)
                validate_refs(refs,{**old_sources,**sources})
                counts[label]["requests"] += 1
                counts[label]["verified"] += len(refs)
                counts[label]["target_in_results"] += int(target in ids)
                time.sleep(.14)
    return dict(counts)


def candidate_path(client, generation, scopes, receipt, probes, vector_map, guard):
    """Exercise STL's actual two-channel provider with precomputed local query vectors."""
    sources, bindings = prepare(generation,scopes,receipt)
    values = Counter()
    for target,query in probes[::4]:
        guard()
        source = sources[target][0]
        context = dict(vectors={(receipt["model"],384,query):vector_map[target]})
        rows = wk.scoped_candidates(client,receipt,query,generation,scopes,["public"],
                                    {"_asset_id":source.asset},context,10)
        wk.require(rows["index_uid"] == "weknora:"+client.kb)
        for route in ("sparse","dense"):
            refs = rows[route]
            validate_refs(refs,sources)
            values[route+"_verified"] += len(refs)
            values[route+"_target"] += int(target in [r["id"] for r in refs])
        values["requests"] += 1
    return dict(values)


def keyword_diagnostic(client, generation, scopes, receipt, probes, guard):
    """Distinguish an overlap hit from a missed location, and indexing from ordering."""
    sources, bindings = prepare(generation,scopes,receipt)
    wk.require(client.kb == receipt["kb"])
    result = Counter()
    endpoint = f"knowledge-bases/{client.kb}/hybrid-search"
    meili_path = f"/indexes/{generation.uid}/search"
    for target,q in probes:
        guard()
        includes = {k for k,(s,t) in sources.items() if q in t}
        wk.require(target in includes)
        result["queries"] += 1
        result["more_than_one_source_match"] += int(len(includes)>1)
        resp = meili("POST",meili_path,dict(q=q,limit=20,attributesToSearchOn=["normalized_text"],
            attributesToRetrieve=["id","source_revision"],filter=['channel = "passages"',
                'access_status = "public"', "scope_token IN "+json.dumps(scopes)]))
        validate_refs(resp["hits"],sources)
        result["meili_contains"] += int(any(str(h["id"]) in includes for h in resp["hits"]))
        for label,ids,limit in (("top20",list(bindings),20),("top120",list(bindings),120),
                                ("single",[receipt["bindings"][target]["knowledge"]],1)):
            guard()
            response = client.request("POST",endpoint,json=dict(query_text=q,knowledge_ids=ids,
                match_count=limit,disable_vector_match=True))
            refs = wk_results(response,{k:bindings[k] for k in ids})
            if refs is None:
                result[label+"_null"] += 1
                continue
            found = {r["id"] for r in refs}
            wk.require(len(refs)==len(found)<=limit)
            result[label+"_target"] += int(target in found)
            result[label+"_contains"] += int(bool(found & includes))
            result[label+"_nonempty"] += int(bool(found))
            result[label+"_full_window"] += int(len(refs)==limit)
            time.sleep(.1)
    wk.require(prepare(generation,scopes,receipt)[0]==sources)
    return dict(result)


def quote_query(q, index):
    """Select an unambiguous outer pair without editing the source string."""
    pairs = ('""', '“”')
    for pair in (pairs[index % 2], pairs[1 - index % 2]):
        wrapped = pair[0] + q + pair[1]
        if wk._explicit_quote(wrapped) == q:
            return wrapped
    raise wk.Unavailable()


def explicit_quotes(client, generation, scopes, receipt, probes, guard):
    """Control experiment: explicit paired quotes, with no remote model or keyword call."""
    sources,_ = prepare(generation,scopes,receipt)
    times = []
    result = Counter()
    for i,(target,q) in enumerate(probes):
        guard()
        query = quote_query(q,i)
        start = time.monotonic()
        rows = wk.scoped_candidates(client, receipt, query, generation, scopes, ["public"], {}, {}, 20)
        times.append(round((time.monotonic()-start)*1000,2))
        wk.require(rows["index_uid"] == "stl-literal:"+str(generation.pk) and not rows["dense"])
        validate_refs(rows["sparse"],sources)
        ids = [str(row["id"]) for row in rows["sparse"]]
        wk.require(all(q in row["text"] for row in rows["sparse"]))
        result["queries"] += 1
        result["first"] += int(bool(ids) and ids[0] == target)
        result["top20"] += int(target in ids)
        result["verified"] += len(ids)
        time.sleep(.15)
    return dict(**result,p50_ms=sorted(times)[math.ceil(.5*len(times))-1],
                p95_ms=sorted(times)[math.ceil(.95*len(times))-1])


def confirm_quotes(client, generation, scopes, receipt, probes, guard):
    """Second, disjoint sample. The rejected cases only mutate an in-memory copy."""
    from copy import deepcopy
    sources,_ = prepare(generation,scopes,receipt)
    excluded = {key for key,_ in probes}
    alternate = select({k:item for k,item in sources.items() if k not in excluded})
    wk.require(not {q for _,q in probes}.intersection(q for _,q in alternate))
    result = explicit_quotes(client,generation,scopes,receipt,alternate,guard)
    other = deepcopy(receipt)
    key,phrase = alternate[0]
    other["bindings"][key]["source"]["revision"] = "stale"
    query = quote_query(phrase,0)
    blocked = []
    for reason,manifest,scope,value in (
            ("outside",receipt,["outside-pilot"],query),
            ("absent",receipt,scopes,quote_query(phrase+"未有此句的核对标识",0)),
            ("stale_revision",other,scopes,query)):
        guard()
        try:
            wk.scoped_candidates(client,manifest,value,generation,scope,["public"],{},{},20)
        except wk.Unavailable:
            blocked.append(reason)
        else:
            raise AssertionError("unexpected candidate")
    return dict(results=result,blocked=blocked)
