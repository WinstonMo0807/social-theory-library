"""Inspect two already acknowledged revisions using the isolated, read-only Vue history UI."""
import os
import re
import time
from unittest.mock import patch

import d2_adopted_vue as history
import d2_ordered_native as native
from d2_bound_service import BASE, ROOT, FOLDER, active, read, log, check, safe, sha, TrialGuard, desk

AUDIT = "f5947400405ed0704a1a4c2bfaca1543730e33650f1d4cc285024cb17c754249"
SELECTION = "ca5c2edb521b2fd35d250ebb8a92e61d4de6dc6f9f97906452953497e9f0c36b"


def driver():
    # Retain the existing same-origin request filter and single-login in-memory context.
    js = history.driver()
    for old,new in [
        ("return value?.includes('旧出处复核') && !value?.includes('现行校订核对')",
         "return value?.length===length"),
        ("await main.waitForFunction(() => {\n            const value",
         "await main.waitForFunction(length => {\n            const value"),
        ("===length\n          })", "===length\n          }, job.firstLength)"),
        ("'旧出处复核'", "'机器整理的原文核读草稿'"),
        ("'现行校订核对'", "'机器整理的原文核读草稿'"),
    ]:
        check(js.count(old)==1,"changed_driver")
        js = js.replace(old,new)
    return js


def parameters(kb, pages, journal, digest):
    """Validate both immutable receipt prefixes before asking Vue to open a page."""
    spec = pages[0]["spec"]
    head = digest(["continuous-wiki-1",kb,spec])
    previous = None
    hashes = []
    check(len(pages)==2 and spec["status"]=="draft","expected_two_drafts")
    for n,page in enumerate(pages,1):
        draft = page["draft"]
        body = draft["content"]
        check(page["spec"]==spec and draft["status"]=="draft" and not draft["publication_eligible"]
              and not draft["retrieval_eligible"] and body and
              draft["revision"]==digest([body,draft["dependencies"]]),"invalid_draft")
        proof = digest(draft["dependencies"])
        hashes.append(digest(body))
        head = digest([head,n,hashes[-1],proof])
        common = dict(version=n,projection=head,proof=proof)
        v = journal.read(n,"verified")
        check(v and v["page"] and (n==1 or v["page"]==previous) and
              v==dict(common,page=v["page"]) and journal.read(n,"intent")==dict(common,page=previous),
              "unverified_revision")
        previous = v["page"]
    check(hashes[0]!=hashes[1] and not journal.read(3,"intent") and not journal.read(3,"verified"),
          "unexpected_change")
    links = [digest(url) for url in re.findall(r"\]\((https://books\.winstonmo\.com/reader/[^)]+)\)",body)]
    check(links and len(links)==body.count("]("),"unknown_link")
    initial = spec["title"]+"\n\n"+pages[0]["draft"]["content"]
    return dict(slug=spec["slug"],title=spec["title"],versions=hashes,links=links,
                firstLength=len(initial.encode("utf-16-le"))//2)


def main():
    os.umask(0o077)
    prepared = []
    def prepare(checkpoint,store):
        prepared.extend(native.trial(checkpoint,store,AUDIT,SELECTION))
    native.guarded("worksheet-vue-preflight",prepare)
    report,home,gate = prepared
    from catalog.services.academic_reading import digest
    vue = history.vue
    for location in (BASE,FOLDER,home):
        desk.verify_directory(location)
    folder = FOLDER/("worksheet-vue-"+str(time.time_ns()))
    folder.mkdir(mode=0o700)
    print(folder.name,flush=True)
    with TrialGuard(folder,"worksheet-vue") as monitor:
        def guard():
            monitor.check()
            if desk.request(BASE)!="release":
                raise InterruptedError("operator")
        def current():
            guard()
            native.adopted.confinement()
            check(gate==native.selection(report) and sha(home/("selection-"+native.key(gate)+".json"))==SELECTION,
                  "wrong_target")
            pages,fresh = native.current(guard,report)
            params = parameters(native.adopted.target(),pages,native.Journal(home),digest)
            fresh()
            return params
        job = current()
        driver()
        size = (ROOT/"usage.jsonl").stat().st_size
        with active(folder,guard,None,None) as sample:
            check(current()==job,"changed")
            with patch.object(vue,"driver",driver):
                browser = vue.Vue(folder,read(ROOT/"kb.json")["kb"],guard)
            try:
                check(browser.send("start")["ok"] and browser.send("login")["ok"],"login")
                response = browser.send("wikiDraft",**job)
                state = browser.send("state")["value"]
                v = response.get("value",{})
                check(response["ok"] and v["draft"] and v["notice"] and v["links"]==len(job["links"])
                      and v["readerMatch"] and v["checks"]==[True] and v["active"]==1
                      and v["rows"]==v["automatic"]==2 and v["manual"]==0,"history")
                check(state["login"]==1 and state["authStatus"]==200 and
                      all(state["seen"].get(k) for k in ("wiki","history")) and not any(
                          state[k] for k in ("external","blocked","refresh","errors","uiErrors")), "activity")
                check(sample("wiki") and current()==job and (ROOT/"usage.jsonl").stat().st_size==size,"service")
                log(folder,"verified",versions=2,urls=len(job["links"]),model_calls=0,read_only=True,
                    selection=SELECTION,notice=v["notice"],draft_badges=v["badge"])
            finally:
                browser.close()


if __name__=="__main__":
    safe(main)
