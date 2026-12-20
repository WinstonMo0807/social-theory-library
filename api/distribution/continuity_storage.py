"""Single writer for R2 materialization. The existing rotation alone owns reading-v1/ eviction."""
from base64 import b64encode
from hashlib import md5, sha256
import time

from django.conf import settings

from . import edge_budget as budget, edge
from .continuity import require


def _key(digest):
    require(edge.DIGEST.fullmatch(digest))
    return budget.OFFLINE_PREFIX + digest


def _path(name):
    return budget.root() / name


def _load(name):
    return budget.load(name) if _path(name).exists() else {}


MAX_OBJECTS = 256
INDEX = "continuity-objects.json"
READERS = "continuity-readers.json"
INSTALL = "continuity-install.json"


def collect_retired(client, epoch, *, exclude=()):
    # A lost CAS response or a crash between D1 and the local receipt must never
    # erase a blob used by the current release. Wait for a confirmed install.
    index = _load(INDEX)
    if index.get("epoch") != epoch:
        return
    now = int(time.time())
    old = index["objects"]
    due = [k for k,t in old.items() if t and now-t >= 86400 and k not in exclude]
    for digest in due[:MAX_OBJECTS]:
        name = _key(digest)
        try:
            info = client.head_object(Bucket=settings.R2_BUCKET, Key=name)
        except Exception as exc:
            if getattr(exc, "response", {}).get("Error", {}).get("Code") not in ("404", "NoSuchKey"):
                raise
        else:
            require(info["Metadata"].get("owner")=="stl-continuity-v1" and info["Metadata"].get("sha256")==digest)
            client.delete_object(Bucket=settings.R2_BUCKET, Key=name)
        del old[digest]
    if due:
        budget.save(INDEX, index)


def materialize(client, batch, epoch):
    # Caller holds the same sync lock used by hot rotation, including during the D1 pointer change.
    target = set(batch.files) | set(batch.reused) | {row["hash"] for row in batch.history.values()}
    collect_retired(client, epoch, exclude=target)
    objects, staging, pending = budget.inventory(client)
    budget.check_protection(objects)
    if pending or sum(staging.values()) > budget.STAGE_BYTES:
        return "uploads-pending"
    if any(objects.get(_key(k)) != size for k,size in batch.reused.items()):
        budget.save(READERS, {})
        return "missing-reader"
    pins = budget.protected()
    for digest,asset in batch.pdfs.items():
        require(edge.eligible(asset, asset) and digest == asset.sha256)
        pins[digest] = asset.byte_size
    hot, offline = budget.partition(objects, pins)
    projected = dict(offline)
    for digest, size in pins.items():
        name = edge.key(digest)
        require(objects.get(name, size) == size)
        projected[name] = size
    for digest,file in batch.files.items():
        name, size = _key(digest), file.stat().st_size
        require(objects.get(name, size) == size)
        projected[name] = size
    if any(_key(row["hash"]) not in projected for row in batch.history.values()):
        budget.save("continuity-history.json", {})
        return "missing-history"
    limit = budget.capacity(sum(projected.values()))
    budget.save("continuity-protected.json", pins)
    budget.save("continuity-reservation.json", {"bytes":sum(projected.values())})
    if sum(hot.values()) > limit:
        # No opportunistic delete. The original manager ranks revocable copies during its next tick.
        return "waiting-for-rotation"
    ready = budget.load("ready.json")
    writes = 0
    for digest,asset in batch.pdfs.items():
        name = edge.key(digest)
        if name not in objects:
            if writes >= 4:
                return "copying-pdfs"
            edge.put(client, asset)
            writes += 1
        else:
            head = client.head_object(Bucket=settings.R2_BUCKET, Key=name)
            require(head["Metadata"].get("sha256")==digest and head["ContentLength"]==asset.byte_size)
        if ready.get(digest) != asset.byte_size:
            ready[digest] = asset.byte_size
            budget.save("ready.json",ready)
    # Track attempted PUTs even on timeout. Remember already written randomized
    # ciphertext so a multi-tick release can advance past the first 256 records.
    index = _load(INDEX) or {"epoch":epoch, "objects":{}}
    todo = [k for k in batch.files if _key(k) not in objects]
    for digest in todo[:MAX_OBJECTS]:
        index["objects"].setdefault(digest, int(time.time()))
    budget.save(INDEX, index)
    for digest in todo[:MAX_OBJECTS]:
        file, name = batch.files[digest], _key(digest)
        require(file.stat().st_size <= 25*1024*1024)
        raw = file.read_bytes()
        require(sha256(raw).hexdigest() == digest)
        checksum = md5(raw, usedforsecurity=False).digest()
        result = client.put_object(Bucket=settings.R2_BUCKET, Key=name, Body=raw,
            ContentLength=len(raw), ContentMD5=b64encode(checksum).decode(), ContentType="application/octet-stream",
            CacheControl="private, no-store", Metadata={"sha256":digest, "owner":"stl-continuity-v1"})
        require(result["ETag"].strip('"') == checksum.hex())
        objects[name] = len(raw)
    budget.save("continuity-history.json", {k:v for k,v in batch.history.items() if _key(v["hash"]) in objects})
    budget.save(READERS, {k:v for k,v in batch.readers.items()
                         if all(_key(d) in objects for d in v["objects"])})
    return "copying-objects" if len(todo)>MAX_OBJECTS else "ready"


def prepare_install(batch, epoch):
    """Write a durable intent *before* D1 may install a version and lose its reply."""
    active = set(batch.files) | set(batch.reused) | {row["hash"] for row in batch.history.values()}
    budget.save(INSTALL, {"epoch":epoch, "pins":{k:a.byte_size for k,a in batch.pdfs.items()},
                         "active":sorted(active)})


def confirm_install(epoch):
    """Idempotent under the rotation lock. Never unpin on an ambiguous result."""
    plan = _load(INSTALL)
    if not epoch or plan.get("epoch") != epoch:
        return
    active = set(plan["active"])
    pins = plan["pins"]
    for key in active:
        _key(key)
    current = budget.protected()
    require(all(current.get(k)==size for k,size in pins.items()))
    previous = _load(INDEX).get("objects", {})
    now = int(time.time())
    keep = {k:0 for k in active}
    for digest, retired in previous.items():
        if digest not in active:
            keep[digest] = retired or now
    budget.save(INDEX, {"epoch":epoch, "objects":keep})
    budget.save("continuity-protected.json", pins)
    budget.save("continuity-reservation.json", {"bytes":0})
    _path(INSTALL).unlink()
