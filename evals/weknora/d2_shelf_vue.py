"""Exercise native ?knowledge_id= navigation from a verified list, without copying any Vue code."""
import os
import time
from unittest.mock import patch

import d2_bound_vue as vue
from d2_bound_service import BASE,FOLDER,active,read,log,check,safe,sha,TrialGuard,desk
from d2_bound_online import PIN
import d2_shelf_online as online


def driver():
    check(sha(vue.DRIVER)==vue.DRIVER_SHA,"unchanged_login")
    script=vue.DRIVER.read_text()
    marker="case 'state':return state()"
    check(script.count(marker)==1,"driver")
    return script.replace(marker,r"""case 'target':{
  if(!ready || ![job.kb,job.doc].every(k=>/^[a-f0-9-]{36}$/.test(k)))throw Error()
  const path=detail+job.kb
  const expected='/api/v1/chunks/'+job.doc
  const observed=main.waitForResponse(r=>new URL(r.url()).pathname===expected && r.status()===200,{timeout:20000})
  await goto(path+'?knowledge_id='+job.doc)
  await watchGuide(main)
  await main.locator('.view-mode-btn:visible').last().click({timeout:18000})
  await main.locator('.chunk-index').first().waitFor()
  const first=await main.locator('.chunk-index').count()
  const body=await (await observed).json()
  if(new URL(main.url()).pathname!==path||!body.success||body.total!==job.total||
     !body.data.length||!body.data.every(r=>r.knowledge_base_id===job.kb && r.knowledge_id===job.doc))throw Error()
  const nav=main.locator('.chunk-pagination')
  await nav.getByText('2',{exact:true}).first().click()
  await main.locator('.chunk-index').filter({hasText:/50$/}).waitFor()
  const second=await main.locator('.chunk-index').count()
  return {first,second,correct:true}
 }
 """+marker)


def main():
    os.umask(0o077)
    for d in (BASE,FOLDER):
        desk.verify_directory(d)
    pilot=FOLDER/"public-packets.json"
    check(sha(pilot)==PIN,"pilot")
    cases=online.checked()
    folder=FOLDER/("shelf-vue-"+str(time.time_ns()))
    folder.mkdir(mode=0o700)
    print(folder.name,flush=True)
    with TrialGuard(folder,"shelf-vue") as m:
        def guard():
            m.check()
            if desk.request(BASE)!="release":
                raise InterruptedError("operator")
        with active(folder,guard,None,None) as sample:
            from readonly import g
            from django.contrib.auth import get_user_model
            import edition_desk
            admin=get_user_model().objects.get(username="stl-test-admin",is_active=True)
            def current():
                guard()
                online.confinement()
                return {r["id"]:r for r in edition_desk.catalog(admin)}
            options=current()
            check(len(options)==58,"coverage")
            with patch.object(vue,"driver",driver):
                browser=vue.Vue(folder,read(pilot)["binding"]["kb"],guard)
            try:
                check(browser.send("start")["ok"] and browser.send("login")["ok"],"login")
                for a in (read(pilot),cases[0],cases[1],cases[10],cases[11],cases[10]):
                    check(current()==options,"changed")
                    doc=online.document(a)
                    row=options[doc]
                    check(row["kb"]==a["binding"]["kb"] and row["count"]==a["count"],"catalog")
                    result=browser.send("target",kb=row["kb"],doc=doc,total=row["count"])
                    check(result["ok"] and result["value"]==dict(first=25,second=25,correct=True),"open")
                    check(sample("document"),"health")
                    time.sleep(.75)
                state=browser.send("state")["value"]
                check(state["login"]==1 and state["authStatus"]==200 and not any(
                    state[n] for n in ("refresh","external","errors","blocked","uiErrors")),"activity")
                log(folder,"verified",libraries=3,documents=5,navigations=6)
            finally:
                browser.close()


if __name__=="__main__":
    safe(main)
