"""Open the exact correction draft and its earlier source audit via native Vue, after rollback."""
import os
import time
from unittest.mock import patch

import d2_bound_vue as vue
from d2_bound_service import BASE, ROOT, FOLDER, active, read, log, check, safe, sha, TrialGuard, desk
from d2_adopted_draft import DIR, Journal, public_case, fingerprint, confinement

SEAL = "625bd92a99ea3ac242d9711747a6d647054b04aa9b5fef51a87205f6cb394391"


def driver():
    # The controller never receives URL strings, text, tokens, session data or screenshots.
    check(sha(vue.DRIVER) == vue.DRIVER_SHA, "browser_changed")
    source = vue.DRIVER.read_text()
    start = source.index("  await goto(detail+wiki+'?tab=wiki')",source.index("case 'wikiDraft':"))
    end = source.index("  const body=main.locator",start)
    source = source[:start]+"  await goto(detail+wiki+'?tab=wiki&slug='+encodeURIComponent(job.slug))\n"+source[end:]
    for before,after in [
        ("page.version===3", "page.slug===job.slug && page.title===job.title && page.version===2"),
        ("hash(page.content)===job.versions[2]", "hash(page.content)===job.versions[1]"),
        ("filter({hasText:'v3'})", "filter({hasText:'v2'})"),
        ("for(const version of [2,1])", "for(const version of [1])"),
        ("version===2?'模拟暂撤一处':'两处出处均在本次回读范围内'", "'旧出处复核'"),
        ("await body.filter({hasText:'机器整理的原文核读草稿'}).waitFor()",
         "await body.filter({hasText:'现行校订核对'}).waitFor()"),
        ("const text=await raw.textContent()", """await main.waitForFunction(() => {
            const value = document.querySelector('.wiki-rev-raw-body')?.textContent
            return value?.includes('旧出处复核') && !value?.includes('现行校订核对')
          })
   const text=await raw.textContent()"""),
        ("if(req.method()==='POST' && ready && u.pathname===search)return route.continue()",
         "// No retrieval or writes during the history audit."),
    ]:
        check(source.count(before)==1,"driver_contract")
        source=source.replace(before,after)
    return source


def main():
    from readonly import g
    from catalog.services.academic_reading import digest
    os.umask(0o077)
    for directory in (BASE,FOLDER,DIR):
        desk.verify_directory(directory)
    folder=FOLDER/("adopted-vue-"+str(time.time_ns()))
    folder.mkdir(mode=0o700)
    print(folder.name,flush=True)
    with TrialGuard(folder,"adopted-vue") as m:
        def guard():
            m.check()
            if desk.request(BASE)!="release":
                raise InterruptedError
        def current():
            confinement()
            plan,_=public_case(guard)
            source=fingerprint(plan)
            check(sha(DIR/"selection.json")==SEAL and read(DIR/"selection.json")==source,"expired")
            records=[Journal().read(n,"verified") for n in (1,2)]
            check(all(r and r["version"]==n and r["projection"]==source["projection"]
                      for n,r in enumerate(records,1)) and records[0]["page"]==records[1]["page"],"unconfirmed")
            return plan
        plan=current()
        spec=plan["spec"]
        links=plan["versions"][-1]["links"]
        expected=[digest(v["content"]) for v in plan["versions"]]
        check(links and not plan["versions"][0]["links"] and len(expected)==2,"versions")
        size=(ROOT/"usage.jsonl").stat().st_size
        with active(folder,guard,None,None) as sample:
            check(plan==current(),"changed")
            with patch.object(vue,"driver",driver):
                browser=vue.Vue(folder,read(ROOT/"kb.json")["kb"],guard)
            try:
                check(browser.send("start")["ok"] and browser.send("login")["ok"],"login")
                response=browser.send("wikiDraft",slug=spec["slug"],title=spec["title"],versions=expected,links=links)
                status=browser.send("state")["value"]
                v=response.get("value",{})
                check(response["ok"] and v["draft"] and v["notice"] and v["links"]==len(links)
                      and v["readerMatch"] and v["checks"]==[True] and v["active"]==1
                      and v["rows"]==v["automatic"]==2 and v["manual"]==0,"history")
                check(status["login"]==1 and status["authStatus"]==200 and
                      all(status["seen"].get(k) for k in ("wiki","history")) and not any(
                          status[k] for k in ("external","blocked","refresh","errors","uiErrors")), "activity")
                check(sample("wiki") and plan==current() and (ROOT/"usage.jsonl").stat().st_size==size,"service")
                log(folder,"verified",versions=2,urls=len(links),model_calls=0,read_only=True)
            finally:
                browser.close()


if __name__=="__main__":
    safe(main)
