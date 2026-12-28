"""Compare frozen same-passage projections. Caller supplies authorized sources and a local session.

No text, titles, ids, answers or vector values go into the returned counters.
"""
from collections import defaultdict
import math
import subprocess
import httpx
import time

from catalog.services.discovery_projection import meili, validate_discovery_results
from catalog.services.discovery_inference import embed_texts
from catalog.services.retrieval.weknora import bind, Unavailable, require, fingerprint
from catalog.services.retrieval.locators import attach_locators


def percentile(values, p):
    return round(sorted(values)[math.ceil(len(values)*p)-1],2)


def compare(client, generation, sources, manifest):
    bindings = bind(sources, manifest, generation)
    require(client.kb == manifest["kb"] and all(source.access == "public" for source,_ in sources.values()))
    sample = defaultdict(list)
    raw = f"knowledge-bases/{client.kb}/hybrid-search"
    failures = defaultdict(int)
    vectors = embed_texts([t[5:18] for _, t in sources.values()], kind="query",
                          expected_artifact=manifest["model"])["vectors"]
    # Group by model role. Mac inference keeps just one model resident.
    for group in ("recall","wk_full_raw","wk_rerank"):
        for (target,(source, text)), vector in zip(sources.items(), vectors, strict=True):
            # A known target, not a judgement that the other hits are irrelevant.
            query = text[5:18]
            require(len(query.strip()) >= 4)
            ids = list(sources)
            scoped = {"filter":["channel = passages","access_status = public",
                      "id IN ["+",".join(f'"{key}"' for key in ids)+"]"],
                      "limit":20,"attributesToRetrieve":["id","source_revision"]}
            params = dict(query_text=query,knowledge_ids=list(bindings),query_embedding=vector,match_count=20)
            def verified(rows):
                out = []
                for hit in rows:
                    mapping=bindings[hit["knowledge_id"]]
                    expected = (mapping.get("projection") or mapping["source"])["text_hash"]
                    require(mapping["chunk"] == hit["id"] and fingerprint(hit["content"]) == expected)
                    out.append({"id":mapping["source"]["document"],"source_revision":mapping["source"]["source_revision"]})
                return out
            for name,run in (
                ("meili_keyword", lambda: meili("POST", f"/indexes/{generation.uid}/search",
                    {**scoped,"q":query,"attributesToSearchOn":["normalized_text"]})["hits"]),
                ("meili_vector", lambda: meili("POST", f"/indexes/{generation.uid}/search",
                    {**scoped,"q":"","vector":vector,"hybrid":{"embedder":"discovery","semanticRatio":1.0}})["hits"]),
                ("wk_keyword",lambda:client.search(query,bindings,20,mode="keyword")),
                ("wk_vector",lambda:client.search(query,bindings,20,vector=vector,mode="vector")),
                ("wk_hybrid",lambda:client.search(query,bindings,20,vector=vector)),
                ("wk_full_raw",lambda:verified(client.request("POST","knowledge-search",json=dict(
                    query=query,knowledge_ids=list(bindings),match_count=20,keyword_threshold=0,
                    vector_threshold=0,rerank={"enabled":False}))["data"])),
                ("wk_rerank",lambda:verified(client.request("POST",raw,json={**params,"rerank":{
                    "enabled":True,"top_k":10,"threshold":-100}})["data"])),
            ):
                if (name if name in ("wk_full_raw","wk_rerank") else "recall") != group:
                    continue
                if subprocess.check_output(["/usr/sbin/sysctl","-n","kern.memorystatus_vm_pressure_level"]).strip()==b"4":
                    raise RuntimeError("Mac 内存压力过高，停止评估")
                started=time.monotonic()
                try:
                    hits=run()
                except (httpx.HTTPError, Unavailable):
                    failures[name]+=1
                    sample[name].append(((time.monotonic()-started)*1000,0,0))
                    continue
                elapsed=(time.monotonic()-started)*1000
                rows=attach_locators(validate_discovery_results("passages",hits,["public"]))
                require(len(rows)==len(hits))
                for row in rows:
                    original=sources[str(row["id"])][0]
                    require(row["anchor_id"]==original.anchor and row["locator"]["content_hash"]==original.anchor_hash
                            and row["locator"]["exact"]==row["text"])
                order=[str(r["id"]) for r in rows]
                sample[name].append((elapsed,len(order),order.index(target)+1 if target in order else 0))
    return {name:dict(n=len(rows), failures=failures[name], checked=sum(n for _,n,_ in rows),
            hit20=sum(1<=rank<=20 for _,_,rank in rows), first=sum(rank==1 for _,_,rank in rows),
            top3=sum(1<=rank<=3 for _,_,rank in rows),
            p50=percentile([t for t,_,_ in rows],.5),p95=percentile([t for t,_,_ in rows],.95))
            for name,rows in sample.items()}
