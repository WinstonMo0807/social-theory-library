"""Two-way synchronization for one Mac and one explicitly enrolled D1 deployment."""
from functools import partial
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from django.conf import settings
import httpx

from . import edge_budget as budget
from .continuity import pull_batch, require, run_query
from .continuity_export import Objects, digest, encode, selection
from .continuity_storage import collect_retired, materialize, committed, INDEX, READERS


def origin_healthy(config):
    # Read the independent startup probe. A responsive database alone is insufficient.
    path = Path(config["boot_report"])
    try:
        if not 0 <= time.time()-path.stat().st_mtime <= 420:
            return False
        boot = subprocess.check_output(["/usr/sbin/sysctl","-n","kern.bootsessionuuid"],text=True,timeout=5).strip()
        report = json.loads(path.read_bytes())
        if report["boot_id"] != boot or not report["tunnels_up"] or not all(
            report["checks"].get(k)=="ok" for k in ("services","mounts","nas","redis","lan","pdf")):
            return False
        with httpx.Client(timeout=8, trust_env=False, follow_redirects=False) as client:
            response = client.get("https://books.winstonmo.com/api/ready/", headers={"Cache-Control":"no-cache"})
            info = response.json()
            return response.status_code==200 and info.get("status")=="ready" and info.get("database") is True and (
                info.get("pending_migrations")==0 and info.get("service")=="social-theory-library-api")
    except (OSError, ValueError, KeyError, httpx.HTTPError, subprocess.SubprocessError):
        return False


def public_release(config, stamp):
    # Rebuild only after a catalogue change. Partial collections never receive the final name.
    cache = budget.root() / "continuity-builds"
    cache.mkdir(exist_ok=True,mode=0o700)
    final = cache / stamp
    if not final.exists():
        tools, web = Path(config["tools"]), Path(config["web"])
        require(tools.is_absolute() and web.is_absolute() and Path(config["node"]).is_absolute())
        child = {"PATH":os.environ["PATH"],"HOME":os.environ["HOME"],"WRANGLER_SEND_METRICS":"false",
                 "PYTHONDONTWRITEBYTECODE":"1","STL_RENDER_ONLY":"1","CI":"true"}
        with tempfile.TemporaryDirectory(dir=cache) as folder:
            source, dest = Path(folder)/"source", Path(folder)/"objects"
            for command in ([sys.executable,"-B",tools/"collect.py",source],
                            [config["node"],tools/"exercise.cjs",web,source,dest]):
                subprocess.run(command,check=True,env=child,cwd=folder,timeout=800,
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            require((dest/"inventory.json").is_file())
            (dest/".continuity-build").touch(mode=0o600)
            dest.rename(final)
        # Retain the previous day for retries. Never recurse into arbitrary paths
        # or clean the source collection / operator-supplied web release.
        for directory in cache.iterdir():
            marker = directory/".continuity-build"
            if (directory != final and re.fullmatch("[a-f0-9]{64}",directory.name)
                    and not directory.is_symlink() and marker.is_file()
                    and time.time()-marker.stat().st_mtime > 86400):
                entries = list(directory.iterdir())
                if all(p.is_file() and not p.is_symlink() and (p.name in ("inventory.json",marker.name)
                       or re.fullmatch("[a-f0-9]{64}",p.name)) for p in entries):
                    for file in entries:
                        file.unlink()
                    directory.rmdir()
    return final


def state(query,release):
    rows = query("SELECT mode,epoch,revision,pending,covered,valid_until,healthy,fingerprint,"
                 "COALESCE((SELECT MAX(seq) FROM journal),0) AS last,unixepoch() AS clock "
                 "FROM continuity_state WHERE singleton=1 AND release=?", [release])
    require(len(rows)==1)
    return rows[0]


def restrict(query, selected):
    # Revoke before expensive I/O. An incomplete export can never broaden access.
    policy = {k:v["policy"] for k,v in selected.actors.items()}
    query("UPDATE identities SET enabled=0 WHERE enabled=1 AND policy IS NOT NULL AND "
          "(actor,policy) NOT IN (SELECT key,value FROM json_each(?))",
          [encode(policy).decode()])
    docs = {k:str(a.edition.active_catalog_revision.document_revision_id) for k,a in selected.assets.items()}
    query("UPDATE grants SET disabled=1 WHERE disabled=0 AND managed=1 AND "
          "(asset,document) NOT IN (SELECT key,value FROM json_each(?))",
          [encode(docs).decode()])


def activate(query, release, before, fingerprint, payload, cursor):
    # This statement and the D1 trigger form one SQLite transaction. A late cloud append,
    # pending origin request, concurrent tick or operator pause leaves the old release in place.
    raw = encode(payload)
    require(len(raw) <= 950_000)
    return bool(query("UPDATE continuity_state SET epoch=?,payload=?,mode='prepared',covered=?,"
        "valid_until=unixepoch()+604800,fingerprint=?,healthy=0,revision=revision+1 "
        "WHERE singleton=1 AND release=? AND mode=? AND epoch=? AND revision=? AND pending=0 "
        "AND EXISTS(SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='install_snapshot') "
        "AND COALESCE((SELECT MAX(seq) FROM journal),0)=? RETURNING epoch",
        [payload["epoch"],raw.decode(),cursor,fingerprint,release,before["mode"],before["epoch"],before["revision"],cursor]))


def _storage():
    from ingestion.services.r2_staging import r2_client
    require(settings.STL_EDGE_PDF)
    return r2_client()


def _unchanged(query, before, release, selected, storage):
    # Retrying an interrupted revocation must also handle a subsequent re-enable,
    # even when the effective permissions have returned to their original values.
    if query("SELECT 1 FROM grants WHERE disabled=1 UNION ALL SELECT 1 FROM identities "
             "WHERE enabled=0 AND actor IN (SELECT value FROM json_each(?)) LIMIT 1",
             [encode(list(selected.actors)).decode()]):
        return None
    if before["mode"]=="stale":
        rows = query("UPDATE continuity_state SET mode='prepared',revision=revision+1 "
                     "WHERE singleton=1 AND release=? AND mode='stale' AND epoch=? AND pending=0 "
                     "AND revision=? AND valid_until>unixepoch() RETURNING mode",
                     [release,before["epoch"],before["revision"]])
        return {"state":"prepared" if rows else "changed"}
    if (budget.root()/INDEX).exists() and any(t and time.time()-t >= 86400
                                             for t in budget.load(INDEX)["objects"].values()):
        with budget.lock("sync",wait=False):
            collect_retired(storage or _storage(), before["epoch"])
    return {"state":"current","cursor":before["covered"]}


def synchronize(config,key,*,query=None,storage=None,ready=origin_healthy,render=public_release):
    release = config["release"]
    require(re.fullmatch("[a-z0-9-]{1,60}",release) and len(key)==32)
    connection = {k:config[k] for k in ("account_id","database_id","token")}
    query = query or partial(run_query,**connection)
    before = state(query,release)
    mode = before["mode"]
    if mode=="paused":
        return {"state":"paused"}
    selected = selection(config)
    restrict(query,selected)
    if before["pending"]:
        return {"state":"origin-writing"}
    if not ready(config):
        if before["healthy"]:
            query("UPDATE continuity_state SET healthy=0 WHERE singleton=1 AND release=?", [release])
        return {"state":"origin-unhealthy"}
    cursor = before["covered"]
    if mode=="cloud":
        result = pull_batch(**connection,key=key,query_fn=query)
        cursor = result["cursor"]
        if cursor != before["last"]:
            return {"state":"catching-up", **result}
        if not 60 <= before["clock"]-before["healthy"] <= 420:
            if not before["healthy"] or before["clock"]-before["healthy"] > 420:
                query("UPDATE continuity_state SET healthy=unixepoch() WHERE singleton=1 AND release=? "
                      "AND mode='cloud' AND epoch=?", [release,before["epoch"]])
            return {"state":"checking-recovery", **result}
        selected = selection(config)
    require(cursor==before["last"])
    window = before["clock"] // 86400
    stamp = digest([release,selected.public,window])
    fingerprint = digest([stamp,selected.private,config["database_id"]])
    if mode in ("prepared","stale") and before["fingerprint"]==fingerprint and before["valid_until"]>before["clock"]+86400:
        result = _unchanged(query,before,release,selected,storage)
        if result:
            return result
    if mode=="prepared":
        changed = query("UPDATE continuity_state SET mode='stale' WHERE singleton=1 AND release=? AND epoch=? "
                        "AND mode='prepared' AND revision=? RETURNING mode",[release,before["epoch"],before["revision"]])
        if not changed:
            return {"state":"changed"}
        before["mode"]="stale"
    folder = render(config, stamp)
    with tempfile.TemporaryDirectory(dir=budget.root()) as scratch:
        batch = Objects(scratch)
        cache = budget.root() / "continuity-history.json"
        previous = budget.load(cache.name) if cache.is_file() else {}
        readers = budget.load(READERS) if (budget.root()/READERS).is_file() else {}
        payload = batch.build(selected,key,previous,stamp,readers)
        payload["public"] = batch.public_files(folder)
        payload["epoch"] = digest([before["epoch"],before["revision"],cursor,fingerprint,payload])
        require(len(encode(payload)) <= 950_000)
        if storage is None:
            storage = _storage()
        with budget.lock("sync",wait=False):
            status = materialize(storage,batch,before["epoch"])
            check = selection(config)
            if (check.private,check.public)!=(selected.private,selected.public):
                restrict(query,check)
                return {"state":"changed"}
            if status!="ready":
                return {"state":status}
            if not ready(config):
                return {"state":"origin-unhealthy"}
            if not activate(query,release,before,fingerprint,payload,cursor):
                return {"state":"changed"}
            committed(batch,payload["epoch"])
        return {"state":"returned" if mode=="cloud" else "prepared", "cursor":cursor,
                "grants":len(payload["grants"]), "public":len(payload["public"]), "pdfs":len(batch.pdfs)}
