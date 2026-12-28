"""Isolated cross-book Wiki and native search. No physical withdrawal or ACL edits."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
import time

from d2_bound_service import run, log, BASE, ROOT, safe, check, read, desk, freeze
from d2_circulation_pair import pair
from d2_shelf_checks import load, meter, quantiles
from d2_unseen import key, SHA, sha

PROGRAM = BASE/"circulation-8VQGFrbg"/"WeKnora"
PIN = "5d34b7b91369d085219f0c4661bfab1badc3909a6f54a915bae9e598b6776c84"
PAIR = "6ad3f626ac5adc76f8696cfc3be582cb505823ed488a414c8b2c2a1278943911"


def publish(head, payload):
    """The build folder is private and the runtime lock is held. Keep every receipt."""
    desk.verify_directory(head.parent)
    if head.exists() or head.is_symlink():
        check(not head.is_symlink() and head.is_file() and head.stat().st_nlink >= 2, "foreign_head")
        epoch = read(head)["Epoch"]
        check(type(epoch) is int and epoch < payload["Epoch"] and
              head.samefile(head.parent/f"scope-{epoch}.json"), "foreign_epoch")
    path = head.parent/f'scope-{payload["Epoch"]}.json'
    with path.open("xb") as f:
        f.write(json.dumps(payload, separators=(",",":")).encode())
        f.flush()
        os.fsync(f.fileno())
    staged = path.with_suffix(".stage")
    os.link(path,staged)
    os.replace(staged,head)
    check(head.samefile(path) and read(head) == payload,"publication")
    return sha(path)


class DraftSession:
    """Issue the draft write only after its exact projected sources pass native controls."""
    def __init__(self, session, versions, prepare, base):
        self.session, self.base_url = session, session.base_url
        self.versions, self.prepare, self.base = versions, prepare, base

    def get(self, *args, **kwargs):
        return self.session.get(*args, **kwargs)

    def post(self, path, *, headers, json):
        check(path == self.base and json["content"] == self.versions[0]["content"], "unexpected_create")
        self.prepare(1)
        return self.session.post(path,headers=headers,json=json)

    def put(self, path, *, headers, json):
        n = json["version"]+1
        check(path.startswith(self.base+"/stl-d2-auto-") and n in (2,3) and
              json["content"] == self.versions[n-1]["content"], "unexpected_update")
        self.prepare(n)
        return self.session.put(path,headers=headers,json=json)


def drill(c, config, folder, sample):
    from readonly import g
    from theory_jobs import Archive
    from django.contrib.auth import get_user_model
    from catalog.models import Asset
    from catalog.services.retrieval.academic_exact import live_scope
    from catalog.services.retrieval.circulation import project
    from catalog.services.retrieval.edition_search import search
    from catalog.services.retrieval.weknora import active_generation
    from d2_model_probe import usage
    from d2_wiki_revision import exercise

    before = meter(c)
    offset = (ROOT/"usage.jsonl").stat().st_size
    head = PROGRAM.parent/"active.json"
    with Archive(BASE/"artifacts") as store:
        books, ids, controls, refresh, isolated = load(c,config,store)
        blocks, recheck, _ = pair(c.guard,store)
    check(key(blocks)==PAIR, "changed_selection")
    selected = list(blocks)
    a,b = (blocks[k]["evidence"]["edition"] for k in selected)
    user = get_user_model().objects.get(username="stl-test-reader",is_active=True)
    editions = list(books)
    check(len(books)==58 and books[a]["access"]==books[b]["access"]=="public", "pair_scope")
    def current(held):
        c.guard()
        user.refresh_from_db(fields=["is_active"])
        check(user.is_active and active_generation() == g, "scope_change")
        _,_,rows = live_scope(user,editions)
        hashes = {str(pk):s for pk,s in Asset.objects.filter(pk__in=[r["asset"] for r in rows])
                  .values_list("pk","sha256")}
        view = project(books,rows,hashes,str(g.pk),blocks,held)
        check(set(view.documents) == {d for e,d in ids.items() if e not in held}, "incomplete_set")
        return view
    holds = [[], [a], []]
    versions = [current(h).comparison(blocks,selected) for h in holds]
    check(versions[0]==versions[2] and versions[1]["dependencies"]==versions[0]["dependencies"][1:]
          and len(versions[0]["dependencies"])==2, "cascade")
    hidden = versions[0]["dependencies"][0]["anchor"]
    check(hidden not in versions[1]["content"] and hidden in versions[2]["content"], "stale_reference")
    marker = {}
    trials = []
    def active():
        c.guard()
        check(marker and time.time_ns() < marker["expires"] and sha(head)==marker["sha"]
              and current(marker["off"]) == marker["view"],"stale_projection")
    def attempt(selected_ed, e, label, mode="vector", implicit=False):
        elapsed = []
        def request(method,path,json):
            active()
            check(method=="POST" and not elapsed and
                  set(json["knowledge_ids"]) == {ids[x] for x in selected_ed}, "wrong_scope")
            if implicit:
                check(len(json["knowledge_base_ids"])==1, "unrestricted_kb")
                json.pop("knowledge_ids")
            start = time.monotonic()
            result = c.session.post(path,json=json).raise_for_status().json()
            elapsed.append((time.monotonic()-start)*1000)
            check(all(v["knowledge_id"] in marker["view"].documents for v in result["data"] or []),
                  "held_native_hit")
            return result
        window,vector = controls[e]
        principal = None if all(books[x]["access"]=="public" for x in selected_ed) else user
        hits = search(request,principal,selected_ed,books,g,"" if mode=="vector" else "社会",active,
                      mode=mode,limit=5,vector=vector if mode!="keyword" else None)
        held_only = not set(selected_ed).difference(marker["off"])
        check(len(elapsed)==1 and bool(hits)!=held_only, "unexpected_hits")
        trials.append(dict(label=label, stage=marker["n"], mode=mode, n=len(hits), implicit=implicit,
                           ms=round(elapsed[0],2), known=window in {str(h["id"]) for h in hits}))
    def prepare(n):
        isolated()
        recheck()
        check(sample("edition_"+str(n)),"readiness")
        held = holds[n-1]
        view = current(held)
        check(view.comparison(blocks,selected) == versions[n-1], "draft_drift")
        payload = view.payload(SHA,time.time_ns())
        marker.update(n=n, view=view, off=held, expires=payload["Expires"], sha=publish(head,payload))
        for mode in ("vector","keyword","hybrid"):
            attempt([a],a,"selected",mode)
        attempt([a],a,"whole_pilot_kb",implicit=True)
        attempt([b],b,"other")
        attempt([a,b],a,"pair")
        attempt(editions,a,"all")
        check(sample("checked_"+str(n)),"readiness")
        active()
        recheck()
        log(folder,"projected",n=n,documents=len(view.documents),blocks=len(versions[n-1]["dependencies"]),
            snapshot=marker["sha"],queries=len(trials))
        active()
    def live(deep):
        c.guard()
        if deep:
            recheck()
        if marker:
            active()
    wiki_file = ROOT/"wiki.json"
    check(not wiki_file.is_symlink() and wiki_file.stat().st_mode & 0o077 == 0, "wiki_binding")
    kb = read(wiki_file)["kb"]
    session = DraftSession(c.session,versions,prepare,f"knowledgebase/{kb}/wiki/pages")
    client = SimpleNamespace(kb=c.kb,session=session)
    exercise(client,kb,versions,folder,log,live)
    if not marker:
        prepare(3)
    check(marker["n"]==3 and not marker["off"], "incomplete_recovery")
    isolated()
    active()
    check(not usage(ROOT/"usage.jsonl",offset) and meter(c)==before and sample("final"), "side_effects")
    receipt = freeze(folder/"results.json",dict(pair=PAIR, program=PIN, source=SHA, trials=trials,
        simulated=True, wiki=sha(folder/"wiki-versions.json"), models=0, restored=True))
    log(folder,"summary",receipt=receipt,queries=len(trials),models=0,
        stage_counts=[sum(t["n"] for t in trials if t["stage"]==i) for i in (1,2,3)],
        timings=quantiles([r["ms"] for r in trials]))


if __name__=="__main__":
    safe(lambda:run("circulation",drill,PROGRAM,PIN))
