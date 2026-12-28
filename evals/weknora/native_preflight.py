"""Offline upstream transformation check for additional reader-public text only."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import time

from library_audit import append, check_pressure, inspect_batch


def public_batches(directory, binary, verified_plan, *, batch=200):
    """Exclude the separately verified pilot edition. Never write the text or call an API."""
    from django.db import connection
    from django.db.models.fields.json import KeyTextTransform
    from catalog.discovery_index_models import DiscoveryDocument
    from catalog.services.discovery_projection import active_generation
    from catalog.services.discovery_sources import edition_scope_records
    from catalog.services.retrieval.weknora import manual_projection, require

    require(1 <= batch <= 200)
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        require(cursor.fetchone()[0] == "on")
    generation = active_generation()
    catalog = sorted(edition_scope_records(["public"]))
    pilot = json.loads(Path(verified_plan).read_text())
    require(pilot["complete"] and pilot["header"]["generation"] == str(generation.pk))
    skip = {r["scope"] for r in pilot["sources"].values()}
    require(len(skip) == 1 and skip <= {s for _, _, s in catalog})
    marker = sha256(json.dumps([str(generation.pk),catalog,sorted(skip),
                               sha256(Path(binary).read_bytes()).hexdigest()]).encode()).hexdigest()
    path = Path(directory) / ("native-public-"+marker+".jsonl")
    prior = {}
    if path.exists():
        prior = {r["index"]:r for r in map(json.loads,path.read_text().splitlines())}
    for index, (edition, revision, scope) in enumerate(catalog):
        if scope in skip or prior.get(index,{}).get("complete"):
            continue
        check_pressure()
        docs = DiscoveryDocument.objects.filter(generation=generation, channel="passages",
            source_type="edition", source_id=edition, source_revision=revision,
            scope_token=scope, access_status="public", keyword_ready=True)
        last = prior.get(index,{}).get("cursor")
        counters = Counter(prior.get(index,{}).get("observed",{}))
        while True:
            check_pressure()
            require(generation == active_generation() and (edition,revision,scope) in edition_scope_records(["public"]))
            qs = docs.filter(pk__gt=last) if last else docs
            rows = list(qs.order_by("pk").annotate(span=KeyTextTransform("evidence_span_id","payload"))
                        .values("id","document_revision_id","text","span","keyword_ready","vector_ready")[:batch])
            if not rows:
                require(counters["submitted"] == docs.count())
                append(path, dict(index=index,observed=counters,complete=True))
                break
            require(inspect_batch(rows)["verified"] == len(rows))
            projected = [manual_projection(r["text"]) for r in rows]
            check_pressure()
            stream = "".join(json.dumps(t,ensure_ascii=False)+"\n" for t,_ in projected)
            result = subprocess.run([str(binary)],input=stream,capture_output=True,
                    text=True,timeout=15,check=True,env={"GOMAXPROCS":"1","GOMEMLIMIT":"144MiB",
                    "PATH":os.environ["PATH"]})
            counts = json.loads(result.stdout.splitlines()[-1])
            require(sum(counts.values()) == len(rows))
            counters.update(counts)
            counters["submitted"] += len(rows)
            counters["rebased"] += sum(off is not None for _,off in projected)
            last = str(rows[-1]["id"])
            append(path, dict(index=index,cursor=last,observed=counters,complete=False))
            time.sleep(.1)
    require(generation == active_generation() and catalog == sorted(edition_scope_records(["public"])))
    print("additional public editions", len(catalog)-len(skip))
