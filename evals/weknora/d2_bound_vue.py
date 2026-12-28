"""Exercise existing Vue controls, including the final three chunks, in an ephemeral context."""
import json
import os
import subprocess
import time

from d2_console import Session,NODE,CORE,DRIVER,DRIVER_SHA,observed
from d2_bound_online import PIN
from d2_bound_service import BASE,ROOT,FOLDER,NAME,active,read,log,check,safe,sha,TrialGuard,desk


def driver():
    check(sha(DRIVER)==DRIVER_SHA,"console_changed")
    source=DRIVER.read_text()
    # Reuse the reviewed login, request policy, error redaction and all control interactions.
    changes=[
        ("const kb=read('kb').kb,", "const kb=read('d2-20261225/edition-standard-1/binding').kb,"),
        ("STL · 原文核验（隔离样本）",NAME),
        ("case 'state':return state()", """case 'edition':{
  if(!ready || !doc || !new URL(doc.url()).pathname.endsWith('/'+kb))throw Error()
  await doc.locator('.view-mode-btn').last().click()
  const labels=doc.locator('.chunk-index')
  await labels.first().waitFor()
  const nav=doc.locator('.chunk-pagination')
  await nav.waitFor()
  const before=seen.chunk||0
  await nav.getByText('26',{exact:true}).first().click()
  await doc.locator('.chunk-index').filter({hasText:/628$/}).waitFor()
  const last=await labels.count()
  const body=await doc.locator('.md-content:visible').count()
  await nav.getByText('1',{exact:true}).first().click()
  await doc.locator('.chunk-index').filter({hasText:/25$/}).waitFor()
  return {last,body,first:await labels.count(),requests:seen.chunk-before}
 }
 case 'state':return state()""")]
    for before,after in changes:
        check(source.count(before)==1,"selector")
        source=source.replace(before,after)
    return source


class Vue(Session):
    def __init__(self,folder,kb,guard):
        self.folder,self.kb,self.guard=folder,kb,guard
        env={k:os.environ[k] for k in ("HOME","PATH","TMPDIR","LANG") if k in os.environ}
        self.proc=subprocess.Popen([NODE,"-e",driver()],cwd=folder,env=dict(env,LAB=str(ROOT),STL_PLAYWRIGHT_CORE=str(CORE)),
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)


def main():
    os.umask(0o077)
    for d in (BASE,FOLDER):
        desk.verify_directory(d)
    seal=FOLDER/"public-packets.json"
    check(sha(seal)==PIN and read(seal)["binding"]==read(FOLDER/"binding.json"),"kb")
    folder=FOLDER/("vue-"+str(time.time_ns()))
    folder.mkdir(mode=0o700)
    print(folder.name,flush=True)
    with TrialGuard(folder,"edition-vue") as m:
        def guard():
            m.check()
            if desk.request(BASE)!="release":
                raise InterruptedError("operator")
        with active(folder,guard,None,None) as sample:
            v=Vue(folder,read(seal)["binding"]["kb"],guard)
            try:
                check(v.send("start")["ok"] and v.send("login")["ok"],"login")
                for op in ("inventory","chunks"):
                    result=v.send(op)
                    check(observed(op,result,v.send("state")["value"]) and sample(op),"control")
                    if op=="inventory":
                        check(result["value"]["visible"]==1,"inventory")
                    else:
                        check(result["value"]["chunks"]==25,"initial")
                reply=v.send("edition")
                status=v.send("state")["value"]
                check(reply["ok"],"navigation")
                observed_pages=reply["value"]
                check(observed_pages["last"]==observed_pages["body"]==3 and observed_pages["first"]==25
                       and observed_pages["requests"]==2 and sample("pagination"),"pages")
                check(status["login"]==1 and status["authStatus"]==200 and not any(
                    status[n] for n in ("refresh","external","errors","blocked","uiErrors")),"activity")
                log(folder,"vue_verified",documents=1,first=25,last=3,returned=True)
            finally:
                v.close()


if __name__=="__main__":
    safe(main)
