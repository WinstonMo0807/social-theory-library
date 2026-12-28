"""Exercise only the existing loopback pilot via its reviewed ephemeral browser."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import time
import traceback

from pressure_guard import TrialGuard, mac_level
from deep_read import BASE, ROOT, desk

LIVE=ROOT/"standard-live-20261224"
DRIVER=Path(__file__).with_name("d2_browser.cjs").resolve()
CORE=Path.home()/".npm/_npx/31e32ef8478fbf80/node_modules/playwright-core"
NODE="/Applications/ChatGPT.app/Contents/Resources/node"
DRIVER_SHA="028c405b550179381bdcddb5ed8cee429b6dfa8953fe6cc89c73ba6ba03dd7e8"
WIKI_BUILD=BASE/"wiki-go-fzbrwA02"/"WeKnora.trial"
WIKI_SHA="3cf396076693d19d9b929de9e47dd4fd891295d6295ac817f4fa64f55d7adacc"
FOCUS_BUILD=BASE/"focus-live-tfQtkOQm"/"WeKnora.trial"
FOCUS_SHA="85f4692665854f587f984696710395f790a21dc7ff705232c6a0d49bf4e99303"


def log(folder, stage, **facts):
    with (folder/"steps.jsonl").open("a") as out:
        print(json.dumps(dict(at=time.time(),stage=stage,**facts)),file=out)
    print(stage, facts,flush=True)


def check(ok,code):
    if not ok:
        raise RuntimeError(code)


class Session:
    def __init__(self, folder, kb, guard):
        self.folder,self.kb,self.guard=folder,kb,guard
        env={k:os.environ[k] for k in ("HOME","PATH","TMPDIR","LANG") if k in os.environ}
        self.proc=subprocess.Popen([NODE,str(DRIVER)],cwd=folder,env=dict(env,LAB=str(ROOT),STL_PLAYWRIGHT_CORE=str(CORE)),
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            self.proc.wait()

    def send(self,op,**kwargs):
        self.guard()
        self.proc.stdin.write(json.dumps(dict(op=op,**kwargs)).encode()+b"\n")
        self.proc.stdin.flush()
        deadline=time.monotonic()+70
        while not select.select([self.proc.stdout],[],[],.8)[0]:
            self.guard()
            check(time.monotonic()<deadline, "browser_timeout")
        response=json.loads(self.proc.stdout.readline())
        self.guard()
        if op!="api":
            log(self.folder,op,response=response)
        return response

    def request(self,method,path,params=None,json=None):
        result=self.send("api",method=method,path=path,params=params,body=json)
        check(result["ok"],"browser_api")
        body=result["value"].get("json") or {}
        check(body.get("success") is True and "data" in body,"bad_upstream")
        return body


def observed(operation,result,state):
    """Require a visible usable control and a successful response from that feature."""
    if not result.get("ok"):
        return False
    value=result.get("value") or {}
    signal={"inventory":"docs","chunks":"chunk","models":"models","queue":"queue",
            "wiki":"wiki","history":"history"}[operation]
    if state.get("seen",{}).get(signal,0)<1:
        return False
    if operation=="inventory":
        return value.get("visible",0)>0
    if operation=="chunks":
        return value.get("chunks",0)>0 and value.get("merged") is True
    if operation=="models":
        return value.get("cards",0)>0 and len(value.get("tabs",[]))==2 and min(value["tabs"])>0
    if operation=="queue":
        return (value.get("visible") is True and value.get("error")==0
                and value.get("refreshed") is True and value.get("available") is True)
    if operation=="wiki":
        return value.get("pages",0)>0
    return value.get("items",0)>1 and value.get("selected")==1 and value.get("switched") is True


def trial(folder,guard,controls_only=False,probe=False,model_probe=False,wiki_probe=False,wiki_view=False,
          focus_probe=False):
    from resource_cycle import wk
    check(not focus_probe or not any((controls_only,probe,model_probe,wiki_probe,wiki_view)),"focus_only")
    program,stamp=(FOCUS_BUILD,FOCUS_SHA) if focus_probe else (WIKI_BUILD,WIKI_SHA)
    with wk.exclusive_operation() as run:
        saved=folder/"WeKnora.before"
        try:
            _trial(folder,guard,run,controls_only,probe,model_probe,wiki_probe,wiki_view,focus_probe)
        finally:
            if (wiki_probe or focus_probe) and saved.exists():
                from deploy import binary,server,new,config,inactive
                check(inactive() and binary(saved)==new,"unsafe_restore")
                if not saved.samefile(server):
                    check(server.samefile(program) and binary(server)==stamp,"unexpected_server")
                    link=folder/"return-link"
                    os.link(saved,link)
                    os.replace(link,server)
                check(binary(server)==new and config()==json.loads((LIVE/"confinement.json").read_bytes()),
                      "restore_failed")
                log(folder,"focus_restored_program" if focus_probe else "wiki_restored_program",sha256=new)


def _trial(folder,guard,run,controls_only,probe,model_probe=False,wiki_probe=False,wiki_view=False,
           focus_probe=False):
    check(not (wiki_probe or wiki_view) or (not (controls_only or probe or model_probe)
          and wiki_probe != wiki_view),"separate_wiki_trial")
    sys.path.insert(0,str(LIVE))
    from deploy import binary,backup,old,new,server,config,sha,wk,inactive
    from resource_cycle import host
    read=lambda p:json.loads(p.read_bytes())
    check(inactive() and wk.ROOT==ROOT and wk.private(ROOT) and wk.private(LIVE)
          and wk.private(ROOT/"admin.json") and sha(DRIVER)==DRIVER_SHA, "isolation")
    check(config()==read(LIVE/"confinement.json") and binary(server)==new and binary(backup)==old,"integrity")
    subprocess.run([NODE,"--check",str(DRIVER)],check=True)
    levels=[]
    for _ in range(5):
        guard()
        levels.append(mac_level())
        time.sleep(1)
    log(folder,"headroom",samples=levels)
    if levels.count(1)<2 or not set(levels)<={1,2}:
        raise InterruptedError("defer")
    from local import catalog
    # Initialize the read-only Django connection before importing the edition helpers.
    g,items,access,rt,dp,idx=catalog()
    from edition_audit import inventory, expected_documents
    from edition_probe import prepare
    from catalog.services.retrieval.weknora import verify_chunk
    added=read(ROOT/"phase3-20261224/receipt.json")
    scopes=sorted({b["source"]["scope"] for b in added["bindings"].values()})
    sources,_=prepare(g,scopes,added)
    check(len(sources)==628,"sample")
    kb=read(ROOT/"kb.json")
    if wiki_probe:
        from d2_wiki_revision import experiment
        wiki_trial=experiment(g,sources,guard)
    if wiki_view:
        from d2_wiki_revision import browser_check
        receipts=[]
        for name,pin in (
                ("console-1798149156410732000","62dea9f5abe7389f654587f7360881e9318659ab771373eb7b2eaeb1fa9ce21f"),
                ("console-1798149530622533000","dd46e74e7164abe4ea74b610cdb53e09246f96dcdadcdcef90bee180f01bf2b5")):
            path=BASE/name/"wiki-versions.json"
            check(wk.private(path) and sha(path)==pin,"changed_wiki_receipt")
            receipts.append(read(path))
        check(receipts[0]["versions"]==receipts[1]["versions"] and
              receipts[0]["page"]!=receipts[1]["page"],"different_comparison")
    previous={}
    def sample(phase):
        guard()
        now=host.sample(previous)
        previous.update(now)
        snapshot=wk.snapshot()
        with (folder/"resource.jsonl").open("a") as out:
            print(json.dumps(dict(phase=phase,metrics=host.public_metrics(now),
                                  services=snapshot["services"],at=time.time())),file=out)
        return snapshot["ready"]
    def interval(phase,ready):
        for i in range(6):
            if i:
                time.sleep(2)
            check(sample(phase)==ready,"state_changed")
    interval("A_before",False)
    guard()
    check(inactive(),"ownership")
    if wiki_probe or focus_probe:
        program,stamp=(FOCUS_BUILD,FOCUS_SHA) if focus_probe else (WIKI_BUILD,WIKI_SHA)
        check(wk.private(program.parent) and binary(program)==stamp and
              binary(server)==new and config()==read(LIVE/"confinement.json"),"trial_binary")
        saved=folder/"WeKnora.before"
        os.link(server,saved)
        link=folder/("focus-link" if focus_probe else "wiki-link")
        os.link(program,link)
        guard()
        check(inactive() and saved.samefile(server) and binary(saved)==new,"changed_server")
        os.replace(link,server)
        new=stamp
        check(binary(server)==new,"wrong_program")
        log(folder,"focus_temporary_program" if focus_probe else "wiki_temporary_program",sha256=new)
    client=None
    try:
        run("start",guard)
        for _ in range(40):
            guard()
            if wk.snapshot()["ready"]:
                break
            time.sleep(1)
        check(sample("ready"),"unavailable")
        pid=wk.jobs()["api"]
        buf=ctypes.create_string_buffer(4096)
        n=ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidpath(pid,buf,len(buf))
        check(n>0 and Path(buf.value.decode()).samefile(server) and sha(server)==new,"running_build")
        interval("B",True)
        outcomes={}
        if model_probe or wiki_probe:
            from d2_model_probe import Pilot,usage
            client=Pilot(kb,added["bindings"],guard)
            client.login(ROOT/"admin.json",kb)
            log(folder,"wiki_preflight" if wiki_probe else "model_preflight",verified=True)
            offset=(ROOT/"usage.jsonl").stat().st_size
        else:
            client=Session(folder,kb["kb"],guard)
            check(client.send("start")["ok"] and client.send("login")["ok"],"login")
            if wiki_view:
                outcomes["wiki_control"]=browser_check(client,receipts[0],sources,g,legacy=True)
                outcomes["wiki_machine"]=browser_check(client,receipts[1],sources,g)
                check(sample("wiki_view"),"health")
            controls=("inventory","chunks") if focus_probe else ("inventory","chunks","models","queue","wiki","history")
            for op in (() if wiki_view else controls):
                result=client.send(op)
                outcomes[op]=observed(op,result,client.send("state")["value"])
                check(sample(op),"health")
        expected=expected_documents(client,read(ROOT/"manifest.json"),added)
        initial=inventory(client,expected,kb["embedding"],guard)
        if focus_probe:
            from d2_focus_live import verify
            verify(client,folder,g,scopes,added,guard,sample)
        if wiki_probe:
            check(wk.private(ROOT/"wiki.json"),"missing_wiki")
            wiki_trial(client,read(ROOT/"wiki.json")["kb"],folder,log)
            check(sample("wiki_revisions") and (ROOT/"usage.jsonl").stat().st_size==offset,"unexpected_usage")
        if probe or model_probe:
            from edition_probe import compare,select,vectors
            # Keep all 628 original public documents in scope for every request.
            # Raw routes share one precomputed vector. Full search embeds internally.
            cases=select(sources)
            check(len(cases)==20,"sample_size")
            encoded,tokens=vectors(cases,g,guard)
            routes=(("wk_full","wk_rerank") if model_probe else
                    ("stl_keyword","wk_keyword","wk_vector","wk_hybrid"))
            report=compare(client,g,scopes,added,cases,encoded,folder/"probe.jsonl",guard,
                           routes=routes,rerank_model=kb["rerank"] if model_probe else None)
            log(folder,"probe",tokens=tokens,summary=report)
            if model_probe:
                counts=usage(ROOT/"usage.jsonl",offset)
                log(folder,"model_usage",counts=counts)
                check(counts.get("embeddings")==counts.get("rerank")==20,"unexpected_model_usage")
            check(set(report)==set(routes) and all(r["n"]==20 and set(r["status"])<={"ok","empty"}
                                                  for r in report.values()),"probe_failed")
            check(sample("probe"),"health")
        selected=[] if controls_only or model_probe or wiki_probe or wiki_view or focus_probe else sorted(expected.items())
        for i,(key,binding) in enumerate(selected,1):
            res=client.request("GET","chunks/"+key)
            check(res["total"]==len(res["data"])==1,"count")
            c=res["data"][0]
            verify_chunk(c,binding)
            check(c["knowledge_id"]==key and c["knowledge_base_id"]==client.kb
                  and c["is_enabled"] and c["content_revision"]==0 and c["index_status"]=="ready","identity")
            if i%32==0:
                log(folder,"readback",verified=i)
                check(sample("readback"),"health")
            time.sleep(.05)
        check(len(expected)==640 and inventory(client,expected,kb["embedding"],guard)==initial,"inventory")
        check(prepare(g,scopes,added)[0]==sources and config()==read(LIVE/"confinement.json"),"source_drift")
        rt.check_scope(g,access,items)
        if wiki_probe:
            from d2_wiki_revision import browser_check
            log(folder,"wiki_inventory",documents=len(expected))
            client.close()
            guard()
            client=Session(folder,kb["kb"],guard)
            check(client.send("start")["ok"] and client.send("login")["ok"],"wiki_login")
            outcomes["wiki_machine"]=browser_check(client,read(folder/"wiki-versions.json"),sources,g)
            check(sample("wiki_view") and (ROOT/"usage.jsonl").stat().st_size==offset,"wiki_health")
            rt.check_scope(g,access,items)
        if model_probe:
            log(folder,"model_inventory",documents=len(expected),ui_tested=False)
            complete=True
        else:
            state=client.send("state")["value"]
            check(state["login"]==1 and not state["refresh"] and state["authStatus"]==200,"session")
            log(folder,"checks",documents=len(expected),readback=len(selected),controls=outcomes)
            complete=all(outcomes.values()) and state["errors"]==state["blocked"]==state["external"]==0
    finally:
        try:
            if client:
                client.close()
        finally:
            run("stop")
            for _ in range(30):
                if inactive():
                    break
                time.sleep(1)
            log(folder,"shutdown",inactive=inactive())
            check(inactive(),"shutdown")
    interval("A_after",False)
    check(complete,"partial_ui")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--focus-probe",action="store_true",help="read-only isolated keyword service and rollback")
    parser.add_argument("--probe",action="store_true",help="repeat the known 20-location protocol on the revised raw endpoint")
    parser.add_argument("--model-probe",action="store_true",help="API only, full search and local rerank on the same 20 probes")
    parser.add_argument("--controls-only",action="store_true",help="repeat native UI checks without repeating a complete segment audit")
    parser.add_argument("--wiki-probe",action="store_true",help="isolated draft only, two public evidence blocks, hold and restore")
    parser.add_argument("--wiki-view",action="store_true",help="read both sealed draft histories in native Vue after rollback")
    args=parser.parse_args()
    if args.focus_probe and any((args.probe,args.model_probe,args.controls_only,args.wiki_probe,args.wiki_view)):
        parser.error("run the bounded keyword trial separately")
    if (args.wiki_probe or args.wiki_view) and (args.model_probe or args.probe or args.controls_only
                                                or args.wiki_probe == args.wiki_view):
        parser.error("run the draft exercise separately")
    if args.model_probe and (args.probe or args.controls_only):
        parser.error("run the model comparison separately")
    os.umask(0o077)
    check(not BASE.is_symlink() and BASE.stat().st_uid==os.getuid() and
          not BASE.stat().st_mode & 0o077,"private_directory")
    folder=BASE/("console-"+str(time.time_ns()))
    folder.mkdir()
    try:
        with TrialGuard(folder,"d2-console") as monitor:
            def checked():
                monitor.check()
                if desk.request(BASE)!="release":
                    raise InterruptedError("operator")
            trial(folder,checked,args.controls_only,args.probe,args.model_probe,args.wiki_probe,args.wiki_view,
                  args.focus_probe)
        if args.focus_probe:
            log(folder,"focus_finished",controls=20,broad=1)
        elif args.model_probe or args.wiki_probe or args.wiki_view:
            log(folder,"wiki_view_finished" if args.wiki_view else
                "wiki_probe_finished" if args.wiki_probe else "model_probe_finished",
                questions=20 if args.model_probe else 0)
        else:
            desk.record(BASE,"console","finished_batch",{})
    except Exception as exc:
        if not (args.model_probe or args.wiki_probe or args.wiki_view or args.focus_probe):
            desk.record(BASE,"console","deferred" if str(exc)=="defer" else "paused" if isinstance(exc,InterruptedError) else "failed",{})
        log(folder,"pause" if isinstance(exc,InterruptedError) else "error",
            kind=type(exc).__name__,where=[(Path(t.filename).name,t.lineno)
                                    for t in traceback.extract_tb(exc.__traceback__)[-5:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)
