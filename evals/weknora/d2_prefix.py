"""After unsealing only. Test membership without changing a score or creating an index."""
from collections import Counter
from contextlib import contextmanager
import json
import os
from pathlib import Path
import plistlib
import select
import subprocess
import sys
import time
import traceback

from d2_unseen import (BASE, ST, ROOT, OLD, LIVE, desk, TrialGuard, shelf, protection, sha,
                       key, locked, pin, freeze, valid)
from d2_compare import SHELF
from d2_voice_cycle import resident
from d2_unseen_score import contains
from pressure_guard import mac_level

SEAL = "45dfdac4df8f5284f4ee648b9b10f2cc3a5e1fdc09c0cd44a0f22ff0cb7765dc"
RESULTS = "19a71ea4f6b6c710701e349a7b637e932bf8596d2c8b38ea0aa99e51ee0c5571"
PROBE = BASE/"focus-go-MiKiLZJc/probe"
DIGEST = "4cad89d24e4992e40501ad4e3b384489394cad3008ab4f5a5359cee7b4df9d42"


def context(check):
    os.environ.update(D=str(OLD),LIVE=str(LIVE),CASE=str(SHELF.parent))
    sys.path.insert(0,str(OLD))
    import source_graph as prior
    items,access,scope = shelf(check)
    g,expected,statuses,rt,dp,idx = prior.catalog()
    valid(expected == items and access == statuses and prior.inactive() and prior.run == OLD
          and prior.live == LIVE and prior.st == ST and
          prior.read(LIVE/"index.json")["updated"] == idx["updatedAt"],"wrong pilot")
    def current():
        scope()
        valid(dp.verify_generation_index(g) == idx,"index drift")
    return prior,g,items,access,current


@contextmanager
def engine(prior,check,monitor):
    local = prior.local
    valid(prior.inactive() and not resident(check) and not PROBE.is_symlink() and
          sha(PROBE)==DIGEST and local.base==LIVE,"busy or changed")
    readings = []
    for _ in range(5):
        check()
        readings.append(mac_level())
        time.sleep(1)
    if readings.count(1)<2 or not set(readings)<={1,2}:
        monitor.log("deferred.tsv",str(readings))
        raise InterruptedError("headroom")
    with local.vector_only(check):
        valid(local.wk.jobs().get('vector') and local.wk.probe('vector') and
              local.config()==local.read(LIVE/'confinement.json'),"listener")
        cfg=plistlib.loads((local.root/'agents/api.plist').read_bytes())['EnvironmentVariables']
        stamp=local.read(LIVE/'index.json')
        valid(stamp['base']!=cfg['QDRANT_COLLECTION'] and
              stamp['exe']==sha(LIVE/'private-engine'),"collection")
        env=dict(HOME=os.environ['HOME'],PATH=os.environ['PATH'],GOMAXPROCS='1',GOMEMLIMIT='350MiB',
                 STL_FOCUS='read-only',JIEBA_DICT_DIR=str(local.root/'dict'))
        proc=subprocess.Popen([str(PROBE),'-test.run','^TestSTLFocusProbe$','-test.timeout=0'],
             env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,cwd=LIVE)
        def request(**data):
            check()
            proc.stdin.write(json.dumps(data,ensure_ascii=False).encode()+b'\n')
            proc.stdin.flush()
            deadline=time.monotonic()+26
            while time.monotonic()<deadline:
                check()
                if not select.select([proc.stdout],[],[],.4)[0]:
                    continue
                line=proc.stdout.readline()
                valid(line and not line.startswith(b'--- FAIL'),"probe failed")
                if line[:1]==b'{' or line[:1].isdigit():
                    check()
                    return json.loads(line)
            raise TimeoutError("read")
        try:
            valid(request(Base=stamp["base"],ServiceKey=cfg["QDRANT_API_KEY"])==150562,"count")
            yield request
        finally:
            if sys.exc_info()[0] and proc.poll() is None:
                proc.terminate()
            try:
                proc.stdin.close()
                proc.wait(timeout=10)
            except (BrokenPipeError,subprocess.TimeoutExpired):
                if proc.poll() is None:
                    proc.terminate()
                proc.wait()
            proc.stdout.close()
        valid(proc.returncode==0,"probe exit")
    valid(prior.inactive(),"shutdown")


def classify(eligible,total,prefix,targets):
    valid(total>=eligible>=0 and eligible<=len(targets) and
          len(set(prefix))==len(prefix)==min(100,total),"counts")
    if set(prefix)&set(targets):
        valid(eligible>0,"inconsistent prefix")
        return "returned"
    if eligible:
        valid(total>len(prefix),"missing point")
        return "cut"
    return "no_match"


def audit(check,monitor):
    prior,g,items,access,current=context(check)
    from matched_shelf import verified
    from research_tasks import documents
    from theory_jobs import Archive
    data=locked("seal.json",SEAL)
    plan=locked("plan.json",data["plan"])
    results=locked("results.json",RESULTS)
    valid(results["seal"]==SEAL and data["code"]==plan["code"]==pin(check),"drift")
    origins=locked("origins.json",plan["answers"])
    pairs=locked("pairs.json",data["pairs"])
    queries=locked("queries.json",data["questions"])
    allowed={i["edition"]:i for i in items}
    tasks=[]
    with Archive(BASE/"artifacts") as store:
        for uid,origin in origins.items():
            current()
            item=allowed[origin["line"]["edition"]]
            phrase=queries[pairs[uid]["quote"]]
            docs=documents(g,item).filter(text__contains=phrase).values_list("pk",flat=True)
            refs=verified(g,[str(d) for d in docs],access,allowed,check)
            targets=[d for d,v in refs.items() if contains(v,origin["passage"])]
            valid(0<len(targets)<=64,"unindexed")
            for mode in ("quote","question"):
                qid=pairs[uid][mode]
                handle,digest=results["entries"][qid]
                row=store.get(handle)
                valid(key(row)==digest and row["query"]==qid and row["seal"]==SEAL,"archive")
                tasks.append((qid,mode,targets,row["ids"]))
    counts={m:Counter() for m in ("quote","question")}
    rows={}
    valid(len(tasks)==len(queries)==24,"questions")
    for start in range(0,len(tasks),8):
        current()
        with engine(prior,check,monitor) as request:
            for qid,mode,targets,ids in tasks[start:start+8]:
                current()
                raw=request(Query=queries[qid],Allowed=sorted(allowed),Targets=targets)
                prefix=raw.pop("prefix")
                valid(prefix==ids["original"],"prefix drift")
                outcome=classify(raw["eligible"],raw["total"],prefix,targets)
                same=set(prefix)==set(ids["patched"])
                rows[qid]=dict(raw,mode=mode,outcome=outcome,same=same)
                counts[mode].update({outcome:1,"same_set":same,"order_changed":prefix!=ids["patched"]})
                time.sleep(.3)
        print("measured",len(rows),flush=True)
    current()
    valid(data["code"]==pin(check),"drift")
    for m,c in counts.items():
        print(m,dict(c),sorted(v["total"] for v in rows.values() if v["mode"]==m))
    print("diagnostic",freeze(ROOT/"prefix.json",
          dict(seal=SEAL,results=RESULTS,probe=DIGEST,rows=rows,counts=counts)))


def safe(fn):
    try:
        fn()
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-6:]],flush=True)
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)


def main():
    with TrialGuard(ROOT,"prefix-audit") as m:
        audit(lambda:protection(m.check),m)


if __name__=="__main__":
    safe(main)
