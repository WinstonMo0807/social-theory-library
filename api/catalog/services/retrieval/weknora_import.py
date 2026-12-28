"""Bounded proof of import via the upstream manual API, independent of the public serving switch."""
from dataclasses import asdict
import fcntl
import json
import os
import re
from pathlib import Path
import tempfile
import time

from .weknora import manual_projection, MAX_PILOT, revalidate_public, fingerprint, require, Unavailable


def _plain_text(sources):
    # triggerManualProcessing resolves images and binds resource URLs before
    # splitting. This pilot has no evidence contract for those transformations.
    for _, text in sources.values():
        require(not re.search(r"<\s*img|data\s*:\s*image/|resource://|provider://", text, re.I))
        if "![" in text:
            # Avoid misclassifying a sentence end followed by a bracketed note.
            require(not re.search(r"\]\s*\(|http|base64", text, re.I))
    return sources


def checkpoint(destination, state):
    with tempfile.NamedTemporaryFile("w", dir=destination.parent, delete=False) as f:
        json.dump(state,f,ensure_ascii=False,sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,destination)


def ingest(client, generation, sources, path, *, timeout=40, canceled=lambda:False):
    """Call with approved() output only. One dedicated, unshared and unedited pilot KB."""
    path = Path(path)
    require(0 < len(sources) <= 100 and not path.parent.stat().st_mode & 0o077)
    _plain_text(sources)
    path_key = f"knowledge-bases/{client.kb}/knowledge"
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        revalidate_public(sources, generation)
        header = dict(version=1,kb=client.kb,generation=str(generation.pk),
                      model=generation.config_snapshot["embedding_artifact"])
        state = json.loads(path.read_text()) if path.exists() else dict(**header,bindings={},pending={})
        require(all(header[k]==state[k] for k in header))
        known = {}
        total = None
        for page in range(1, MAX_PILOT + 1):
            if canceled():
                raise InterruptedError
            catalog = client.request("GET", path_key, params={"page_size":100, "page":page})
            if total is None:
                total = catalog["total"]
            require(total == catalog["total"] and 0 <= total <= MAX_PILOT)
            for item in catalog["data"] or []:
                require(item["title"] not in known)
                known[item["title"]] = item["id"]
            if len(known) == total:
                break
            require(catalog["data"] and len(known) < total)
        require(total == len(known) and len(known) + sum("STL-"+k not in known for k in sources) <= MAX_PILOT)
        for key,(source,text) in sources.items():
            require(key==source.document and source.generation==state["generation"]
                    and fingerprint(text)==source.text_hash and source.access=="public")
            if canceled():
                raise InterruptedError
            projected, offsets = manual_projection(text)
            title = "STL-"+key
            previous = state["bindings"].get(key)
            if previous:
                require(previous["source"]==asdict(source) and previous["knowledge"]==known.get(title))
            if title not in known:
                revalidate_public({key: sources[key]}, generation)
                # Once an ambiguous POST is recorded, never issue another until
                # the operator can establish that the upstream write did not commit.
                require(key not in state["pending"])
                if canceled():
                    raise InterruptedError
                state["pending"][key]=source.text_hash
                checkpoint(path,state)
                data=client.request("POST",path_key+"/manual", json=dict(title=title,content=projected,
                    status="publish",process_config=dict(summary_enabled=False,graph_enabled=False)))["data"]
                known[title]=data["id"]
            knowledge = known[title]
            deadline=time.monotonic()+timeout
            while True:
                if canceled():
                    raise InterruptedError
                response=client.request("GET",f"chunks/{knowledge}")
                chunks=response["data"] or []
                if chunks and all(c["index_status"]=="ready" for c in chunks):
                    break
                if time.monotonic() >= deadline or any(c["index_status"]=="failed" for c in chunks):
                    raise Unavailable()
                time.sleep(.4)
            require(response["total"]==len(chunks)==1)
            c=chunks[0]
            require(c["knowledge_id"]==knowledge and c["knowledge_base_id"]==client.kb
                    and c["is_enabled"] and c["chunk_type"]=="text" and c["content_revision"]==0
                    and c["start_at"]==0 and c["end_at"]==len(projected) and c["content"]==projected)
            row = dict(knowledge=knowledge,chunk=c["id"],source=asdict(source))
            if offsets:
                row["projection"] = offsets
            require(not previous or previous==row)
            state["bindings"][key]=row
            state["pending"].pop(key,None)
            checkpoint(path,state)
        require(not set(sources).intersection(state["pending"]))
        if canceled():
            raise InterruptedError
        revalidate_public(sources, generation)
        return state


def _plan_snapshot(generation, scopes):
    from .weknora import scope_plan
    rows = scope_plan(generation, scopes, ["public"])
    keys = [(str(pk), scope) for pk, scope in rows]
    header = {"format": 1, "generation": str(generation.pk),
              "model": generation.config_snapshot["embedding_artifact"],
              "count": len(keys), "inventory": fingerprint(json.dumps(keys))}
    return keys, header


def _read_batch(generation, keys):
    from .weknora import approved
    fresh = approved(generation, sorted({scope for _, scope in keys}), ["public"], {},
                     sample=[key for key, _ in keys])
    return _plain_text(fresh)


def stage_edition(generation, scopes, path, *, guard, batch_size=40):
    """A private, resumable, text-free import plan. No remote writes or model calls."""
    path = Path(path)
    require(1 <= batch_size <= 100 and not path.parent.stat().st_mode & 0o077)
    guard()
    keys, header = _plan_snapshot(generation, scopes)
    with path.with_suffix(".stage.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = json.loads(path.read_text()) if path.exists() else dict(
            header=header, sources={}, complete=False)
        require(state["header"] == header)
        completed = state["sources"]
        require(set(completed) <= {key for key, _ in keys})
        remaining = [r for r in keys if r[0] not in completed]
        for i in range(0, len(remaining), batch_size):
            guard()
            fresh = _read_batch(generation, remaining[i:i+batch_size])
            for key, (source, _) in fresh.items():
                require(source.access == "public")
                completed[key] = asdict(source)
            state["complete"] = False
            checkpoint(path, state)
        guard()
        require(_plan_snapshot(generation, scopes) == (keys, header))
        require(set(completed) == {key for key, _ in keys})
        if not state["complete"]:
            state["complete"] = True
            checkpoint(path, state)
        return state


def import_staged(client, generation, scopes, plan_path, receipt_path, *, guard, batch_size=4):
    """Bounded single-writer execution. Only ingestion, never a serving switch.

    Re-open each batch and compare every field before submitting it. Existing
    entries are read back on resume; a checkpoint by itself grants no authority.
    """
    require(1 <= batch_size <= 100 and Path(plan_path).resolve() != Path(receipt_path).resolve())
    guard()
    plan = json.loads(Path(plan_path).read_text())
    keys, header = _plan_snapshot(generation, scopes)
    require(plan["complete"] is True and plan["header"] == header
            and set(plan["sources"]) == {key for key, _ in keys})

    def cancelled():
        guard()
        return False

    for i in range(0, len(keys), batch_size):
        guard()
        batch = _read_batch(generation, keys[i:i+batch_size])
        require(all(plan["sources"][k] == asdict(source) for k, (source, _) in batch.items()))
        state = ingest(client, generation, batch, receipt_path, canceled=cancelled)
    guard()
    require(_plan_snapshot(generation, scopes) == (keys, header))
    from .weknora import checked_bindings
    require(len(checked_bindings(generation, scopes, ["public"], {}, state)) == len(keys))
    require(not state["pending"] and all(state["bindings"][k]["source"] == src
            for k, src in plan["sources"].items()))
    return state
