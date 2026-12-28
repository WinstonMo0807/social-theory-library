"""After rollback, inspect the exact machine page by slug in upstream's Vue application."""
import os
import time
from unittest.mock import patch

import d2_bound_vue as vue
from d2_bound_service import BASE, FOLDER, active, read, log, check, safe, sha, TrialGuard, desk
from d2_circulation import PAIR, pair, key
from d2_shelf_scope import confinement

ONLINE = FOLDER/"circulation-1798162536477535000"
RESULT = "73f194b3dd46e1e24b45589f50cc3742d3e6d8ca5f8204920f2b827f1ca1dc56"


def driver():
    check(sha(vue.DRIVER)==vue.DRIVER_SHA, "unchanged_browser")
    source = vue.DRIVER.read_text()
    start = source.index("  await goto(detail+wiki+'?tab=wiki')",source.index("case 'wikiDraft':"))
    end = source.index("  const body=main.locator", start)
    source = source[:start]+"  await goto(detail+wiki+'?tab=wiki&slug='+encodeURIComponent(job.slug))\n"+source[end:]
    for before,after in [
        ("机器整理的原文核读草稿","机器整理的跨书核读草稿"),
        ("version===2?'模拟暂撤一处':'两处出处均在本次回读范围内'","'机器整理的跨书核读草稿'"),
        ("const text=await raw.textContent()", """await main.waitForFunction(
           ({title,expected}) => {
             const s=document.querySelector('.wiki-rev-raw-body')?.textContent
             return s?.startsWith(title+'\\n\\n') && (s.match(/https:\\/\\/books[.]winstonmo[.]com\\/reader\\//g)||[]).length===expected
           },{title:job.title,expected:version===2?1:2})
   const text=await raw.textContent()"""),
        ("page.status==='draft'", "page.title===job.title && page.slug===job.slug && page.status==='draft'"),
    ]:
        check(source.count(before)==1, "selector")
        source = source.replace(before,after)
    return source


def main():
    os.umask(0o077)
    desk.verify_directory(FOLDER)
    check(sha(ONLINE/"results.json")==RESULT and read(ONLINE/"results.json")["wiki"]==sha(ONLINE/"wiki-versions.json"),
          "receipt")
    receipt = read(ONLINE/"wiki-versions.json")
    folder = FOLDER/("circulation-vue-"+str(time.time_ns()))
    folder.mkdir(mode=0o700)
    print(folder.name,flush=True)
    with TrialGuard(folder,"circulation-vue") as m:
        def guard():
            m.check()
            if desk.request(BASE)!="release":
                raise InterruptedError("operator")
        from readonly import g
        from theory_jobs import Archive
        from d2_wiki_revision import browser_check
        with Archive(BASE/"artifacts") as store:
            blocks,live,bound = pair(guard,store)
        check(key(blocks)==PAIR and receipt["versions"][0]["dependencies"]==[r["evidence"] for r in blocks.values()],
              "pair_changed")
        with active(folder,guard,None,None) as sample:
            confinement()
            live()
            with patch.object(vue,"driver",driver):
                browser=vue.Vue(folder,read(vue.ROOT/"kb.json")["kb"],guard)
            try:
                check(browser.send("start")["ok"] and browser.send("login")["ok"], "login")
                check(browser_check(browser,receipt,bound,g), "browser_history")
                status = browser.send("state")["value"]
                check(status["login"]==1 and status["authStatus"]==200 and not any(
                    status[k] for k in ("refresh","external","errors","blocked","uiErrors")), "activity")
                live()
                check(sample("wiki"), "health")
                log(folder,"verified",draft=True,revisions=3,urls=2,history_views=2)
            finally:
                browser.close()


if __name__=="__main__":
    safe(main)
