"""Aggregate D2 receipts only. Never open private page bodies in the operations window."""
import fcntl
import json
import math
import os
from pathlib import Path
import stat
import subprocess
import time

PHASES={"review","blind","compare","schedule","across","batch","notebook","packets","plan","leaves","audit","mentions","links","read","console","replay","synthesis"}
COUNTS={"edition","pairs","candidates","books","pages","blank","windows","leaves","mentions","links","processed",
        "pending","holds","units","flagged","relations","calls","outlines","notes","sentences","prepared","tokens","ms","questions","unstructured"}
STATES={"snapshot","deferred","paused","finished_batch","failed"}
PHASES.add("coverage")
PHASES.add("chapter")
PHASES.add("continuity")
PHASES.add("ordered")
COUNTS.update({"packets", "covered", "complete_runs", "runs", "cross_page", "inherited", "repeated", "matched"})
COUNTS.update({"chapter_windows","chapter_slots","chapter_held","overlap","conflicts"})
COUNTS.update({"visited","unread","blank","partial","blocked","eligible","drafts","rejected",
               "touched","clauses","open_clauses","proposals","unresolved","complete"})
ACTIONS={"hold","release","cancel"}


def verify_directory(base):
    if base.is_symlink() or not base.is_dir() or base.stat().st_uid!=os.getuid() or base.stat().st_mode&0o077:
        raise ValueError("require private trial folder")


def last(path):
    if path.is_symlink():
        raise ValueError("invalid receipt")
    if not path.exists():
        return {}
    if not path.is_file() or path.stat().st_uid!=os.getuid() or path.stat().st_mode&0o077:
        raise ValueError("invalid receipt")
    with path.open("rb") as f:
        fcntl.flock(f,fcntl.LOCK_SH)
        f.seek(max(0,os.fstat(f.fileno()).st_size-8192))
        lines=f.read().splitlines()
        if not lines:
            return {}
        value=json.loads(lines[-1])
        if not isinstance(value,dict):
            raise ValueError("invalid status")
        return value


def append(base, name, value):
    verify_directory(base)
    fd=os.open(base/name,os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"a") as f:
        fcntl.flock(fd,fcntl.LOCK_EX)
        if os.fstat(fd).st_uid!=os.getuid() or os.fstat(fd).st_mode&0o077:
            raise ValueError("unsafe log")
        print(json.dumps(dict(at=int(time.time()),**value)),file=f,flush=True)
        os.fsync(fd)


def control(base, action):
    if action not in ACTIONS:
        raise ValueError("unknown operation")
    append(base,"requests.jsonl",dict(action=action))


def request(base):
    verify_directory(base)
    action=last(base/"requests.jsonl").get("action","release")
    if action not in ACTIONS:
        raise ValueError("unknown action")
    if (base/"PAUSE").exists() or (base/"artifacts/PAUSE").exists():
        return "manual"
    return action


def record(base,phase,state,counts):
    if phase not in PHASES or state not in STATES:
        raise ValueError("bad stage")
    values={k:v for k,v in counts.items() if k in COUNTS and type(v) is int and 0<=v<2**63}
    append(base,phase+".status.jsonl",dict(state=state,counts=values))


def busy(base):
    """An open writer is live. Historical successful receipts alone imply no activity."""
    path=base/"artifacts"/"writer.lock"
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError("bad writer path")
    if not path.exists():
        return False
    with path.open("rb") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def model_rss(data):
    """Process RSS only. Never attribute a shared model's footprint to a specific service."""
    processes=[]
    for line in data.splitlines():
        fields=line.strip().split(None,3)
        if len(fields)!=4:
            continue
        pid,parent,amount,command=fields
        processes.append((pid,parent,int(amount)*1024,Path(command).name.lower()))
    if not processes:
        return None
    candidates={pid for pid,_,_,name in processes if name=="ollama"}
    servers={pid for pid,parent,_,_ in processes if pid in candidates and parent not in candidates}
    return dict(servers=sorted(size for pid,_,size,_ in processes if pid in servers),
                workers=sorted(size for _,parent,size,name in processes
                               if parent in servers and name in ("ollama_llama_server","llama-server","ollama")))


def local_runtime():
    try:
        raw=subprocess.check_output(["/bin/ps","-axo","pid=,ppid=,rss=,comm="],timeout=2)
        return model_rss(raw.decode(errors="replace"))
    except (OSError,ValueError,subprocess.SubprocessError):
        return None


def _events(base, seen):
    path=base/"model.jsonl"
    if path.is_symlink():
        raise ValueError("unsafe model log")
    if not path.exists():
        return []
    if not path.is_file() or path.stat().st_uid!=os.getuid() or path.stat().st_mode&0o077:
        raise ValueError("unsafe model log")
    with path.open("rb") as f:
        st=os.fstat(f.fileno())
        identity=(st.st_dev,st.st_ino)
        if identity in seen:
            return []
        seen.add(identity)
        pos=max(0,st.st_size-131072)
        f.seek(pos)
        if pos:
            f.readline(4096)
        lines=f.read(131072).splitlines()[-100:]
    rows=[]
    for line in lines:
        item=json.loads(line)
        if not isinstance(item,dict) or type(item.get("complete")) is not bool:
            raise ValueError("bad model event")
        at=item.get("at",0)
        if type(at) not in (float,int) or not 0<=at<2**63 or not math.isfinite(at):
            raise ValueError("invalid time")
        rows.append((at,item))
    return rows


def usage(base):
    # Only known model writers. Never scan arbitrary directories or return log text.
    seen=set()
    rows=_events(base,seen)
    for name in ("discourse-1","paired-source-1","paired-source-2","paired-source-3",
                 "source-terms-1","titles-1","separate-cue-1"):
        child=base/name
        if child.exists() or child.is_symlink():
            verify_directory(child)
            rows.extend(_events(child,seen))
    if not seen:
        return None
    latest=sorted(rows,key=lambda pair:pair[0])[-100:]
    counts=dict(records=len(latest),incomplete=0,tokens=0,unknown=0)
    for _,item in latest:
        counts["incomplete"]+=int(not item["complete"])
        if all(type(item.get(k)) is int and 0<=item[k]<2**40 for k in ("prompt","generated")):
            counts["tokens"]+=item["prompt"]+item["generated"]
        else:
            counts["unknown"]+=1
    return counts


# Read-only summaries. Never allow the generic progress writer to issue these receipts.
_PRIVATE = {
    "book-compilation":("private_compilation",("lines","first","second","drafts")),
    "book-knowledge":("private_only",("editions","drafts","sheets","excerpts","no_scope","revisit")),
    "context-reread":("private_comparison",("compared","incomplete","pending","already_full")),
    "context-retry":("private_retry",("compared","incomplete","pending")),
    "context-claims":("private_claim_check",("reviewed","incomplete","pending","without_claims",
                                              "no_direct_basis","changed_voice","scope_not_found")),
}
_REQUIRES = {"context-retry":("original","context-reread"),"context-claims":("parent","context-retry")}


def _swap_hundredths(raw):
    if (not isinstance(raw,str) or not raw.isascii() or len(raw)>20
            or not raw.replace(".","",1).isdecimal()):
        raise ValueError("invalid guard count")
    whole,dot,fraction = raw.partition(".")
    if not whole or (dot and not fraction) or len(fraction)>2 or int(whole)>2**40:
        raise ValueError("invalid swap reading")
    return int(whole)*100+int(fraction.ljust(2,"0"))


def recent_resources(base):
    """Completed measurements, independent of admission, review outcomes and current load."""
    reports={}
    # Preparation and retrieval have very different loads. Never infer a completed
    # ranking, a current recommendation or a grade from either resource sample.
    for name,stage,phase in (("discourse-1","compiled-sources","reading-sample"),
                             ("scholar-trial-4","scholar-4","scholar-four-sample"),
                             ("discourse-1","scholar-5-qualify","scholar-five-preparation-sample"),
                             ("scholar-trial-5","scholar-5","scholar-five-sample")):
        folder=base/name
        if not folder.exists() and not folder.is_symlink():
            continue
        verify_directory(folder)
        path=folder/"batch-guard.jsonl"
        if not path.exists() and not path.is_symlink():
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError("invalid resource log")
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
            info=os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077:
                raise ValueError("invalid resource log")
            fcntl.flock(f,fcntl.LOCK_SH)
            offset=max(0,os.fstat(f.fileno()).st_size-65536)
            f.seek(offset)
            lines=f.read(65536).splitlines()
        # Discard a potentially partial first line. Do not scan older history on each refresh.
        for line in reversed(lines[1:] if offset else lines):
            row=json.loads(line)
            if not isinstance(row,dict):
                raise ValueError("bad resource sample")
            if row.get("stage")!=stage:
                continue
            keys=("at","checks","rows","low_room_mib","high_room_mib","out_bytes")
            if (not all(type(row.get(k)) is int and 0<=row[k]<2**63 for k in keys)
                    or not 0<row["rows"]<=row["checks"] or not 0<row["at"]<253402300800
                    or not 0<=row["low_room_mib"]<=row["high_room_mib"]<=2**40):
                raise ValueError("invalid resource counts")
            fields={k:row[k] for k in ("checks","low_room_mib","out_bytes")}
            for k in ("start_swap_mib","end_swap_mib"):
                fields[k+"_hundredths"]=_swap_hundredths(row.get(k))
            reports[phase]=dict(at=row["at"],state="observed_resources",counts=fields)
            break
    return reports


def review_reports(base):
    """Show recorded workload only. Preserve stale heads without displaying their superseded counts."""
    out,heads = {},{}
    for phase,(state,keys) in _PRIVATE.items():
        row = last(base/(phase+".status.jsonl"))
        if not row:
            continue
        stamp = row.get("checkpoint")
        if (row.get("state")!=state or type(row.get("at")) is not int or not 0<=row["at"]<2**63
                or not isinstance(stamp,str) or len(stamp)!=64 or set(stamp)-set("0123456789abcdef")
                or type(row.get("counts")) is not dict):
            raise ValueError("invalid reading receipt")
        if phase in _REQUIRES:
            field,parent = _REQUIRES[phase]
            if parent not in heads or row.get(field)!=heads[parent]:
                out[phase] = dict(at=row["at"],state="stale_reading",counts={})
                continue
        heads[phase] = stamp
        numbers = {k:row["counts"].get(k,0) for k in keys}
        if not all(type(v) is int and 0<=v<2**63 for v in numbers.values()):
            raise ValueError("invalid reading counts")
        if phase=="book-compilation":
            if not ("lines" in row["counts"] and 0<=numbers["second"]<=numbers["first"]<=numbers["lines"]):
                raise ValueError("invalid coverage")
        out[phase] = dict(at=row["at"],state="private_receipt",counts=numbers)
    pause = last(base/"context-session.deferred.jsonl")
    if pause:
        reason = pause.get("reason")
        if (type(pause.get("at")) is not int or not 0<=pause["at"]<2**63 or not isinstance(reason,str)
                or reason not in ("swap","pressure","operator","unavailable","idle_or_budget","headroom",
                                  "resources_or_site","scheduler_paused","site_health_pending",
                                  "scheduler_unavailable","foreground_health_pending")):
            raise ValueError("invalid guard receipt")
        if reason in ("resources_or_site","scheduler_paused","site_health_pending",
                      "scheduler_unavailable","foreground_health_pending"):
            reason = "idle_or_budget"
        cause = pause.get("cause")
        if reason == "swap" and cause in ("recent_writes","cumulative_writes","net_growth"):
            reason = cause
        elif reason in ("pressure","idle_or_budget") and cause == "headroom":
            reason = "headroom"
        elif reason == "idle_or_budget" and cause in ("continuity","in_use","not_idle","unavailable",
                "site_health_pending","foreground_health_pending","scheduler_paused","scheduler_unavailable",
                "model_keepalive_only"):
            reason = "in_use" if cause=="not_idle" else cause
        fields = {}
        for k in ("recent_out_bytes","total_out_bytes"):
            if k in pause:
                if type(pause[k]) is not int or not 0 <= pause[k] < 2**63:
                    raise ValueError("invalid swapout")
                fields[k]=pause[k]
        if fields.get("recent_out_bytes",0)>fields.get("total_out_bytes",0):
            raise ValueError("invalid swapout window")
        room = pause.get("room_mib")
        if room is not None:
            if type(room) is not int or not 0 <= room <= 2**40:
                raise ValueError("invalid headroom")
            fields["room_mib"] = room
        for k in ("swap_mib","limit_mib"):
            raw = pause.get(k)
            if raw is None or (k=="swap_mib" and raw=="None" and reason in ("pressure","operator","unavailable")):
                continue
            fields[k+"_hundredths"] = _swap_hundredths(raw)
        out["reading-guard"] = dict(at=pause["at"],state="guard_"+reason,counts=fields)
    # The page gate samples separately. Its last stop can predate the latest foreground pause.
    folder=base/"discourse-1"
    if folder.exists() or folder.is_symlink():
        verify_directory(folder)
        row=last(folder/"scan-reserve.jsonl")
        if row:
            room,level,at=row.get("room_mib"),row.get("pressure"),row.get("at")
            limit=row.get("limit_mib")
            if (row.get("stage")!="scan-remaining" or type(at) is not int or not 0<=at<2**63
                    or type(limit) is not int or limit!=7680
                    or level not in ("normal","warning","critical",None)
                    or room is not None and (type(room) is not int or not 0<=room<=24576)):
                raise ValueError("invalid scan gate")
            reason=("pressure" if level in ("warning","critical") else
                    "headroom" if level=="normal" and room is not None and room<limit else "unavailable")
            if row.get("reason")!=reason:
                raise ValueError("inconsistent scan gate")
            counts={"threshold_mib":limit}
            if room is not None:
                counts["room_mib"]=room
            out["scan-guard"]=dict(at=at,state="guard_"+reason,counts=counts)
    return out


def status(base):
    if not base.exists():
        return None
    verify_directory(base)
    reports=review_reports(base)
    try:
        reports.update(recent_resources(base))
    except (ValueError,OSError,OverflowError,RecursionError):
        reports["resource-error"]=dict(at=int(time.time()),state="resource_unavailable",counts={})
    for phase in sorted(PHASES):
        row=last(base/(phase+".status.jsonl"))
        if not row:
            continue
        if (row.get("state") not in STATES or type(row.get("at")) is not int
            or not 0<=row["at"]<2**63 or type(row.get("counts")) is not dict):
            raise ValueError("invalid status")
        reports[phase]=dict(state=row["state"],at=row["at"],counts={k:v for k,v in row["counts"].items()
                            if k in COUNTS and type(v) is int and 0<=v<2**63})
    return dict(request=request(base),reports=reports,busy=busy(base),
                runtime=local_runtime(),usage=usage(base))
