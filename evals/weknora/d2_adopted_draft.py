"""Replay confirmed page corrections into an isolated Wiki. No publication or raw text in receipts."""
from argparse import ArgumentParser
from pathlib import Path
from uuid import UUID

from d2_bound_service import BASE, ROOT, FOLDER, check, read, log, run, safe, freeze, sha, members, desk
from d2_console import WIKI_BUILD, WIKI_SHA
from d2_discourse_plan import guarded
from d2_work import shelf
from d2_shelf_scope import confinement, meter

DIR = BASE/"correction-delivery-1"
PROOF = "62c9106546072834f29350c69cb2275ef6e22cfdc17275364b8cf1fe7bea57a3"


def public_case(guard, *, include_local=False):
    from readonly import g
    from django.db import connection
    from django.contrib.auth import get_user_model
    from catalog.models import PageTextRevision
    from catalog.services.academic_reading import authorized_volume, digest
    from catalog.services.retrieval import citation_changes as cc, correction_wiki as wiki, route_documents
    with connection.cursor() as cur:
        cur.execute("SHOW transaction_read_only")
        check(cur.fetchone()[0] == "on", "not_read_only")
    items, access, current = shelf(guard)
    current()
    available = {it["asset"]:it for it in items}
    staff = get_user_model().objects.get(username="stl-test-admin", is_active=True)
    check(len(available) == 58 and set(route_documents.available(staff)) == set(access), "wrong_scope")
    delivered = []
    facts = {}
    events = PageTextRevision.objects.filter(applied_asset_id__in=available.keys(),
        confirmed=True,review_only=False,applied_at__isnull=False).order_by("pk")
    for row in events:
        it = available[str(row.applied_asset_id)]
        status = it["access"]
        if status != "public" and not include_local:
            continue
        current()
        book = authorized_volume(it, access, guard, raw_only=True)
        if include_local:
            local = cc.inspect(row,book,staff,guard)
            edits = local["edits"]
            facts[status] = dict(hunks=len(edits),whitespace=sum(e.whitespace for e in edits),
                old=len(local["before"]),active=len(local["after"]),
                overlapped=sum(bool(s["changes"]) for s in local["before"]),
                claim_links=local["prior_claim_links"],mapped_blocks=local["prior_span_dependencies"],
                coarse=sum(e.coarse for e in edits),contexts=len(cc.samples(edits,row.text)))
        if status == "public":
            delivered.append(wiki.task(row,book,staff,guard))
        elif include_local:
            try:
                wiki.task(row,book,staff,guard)
            except ValueError as exc:
                check(str(exc) == "unavailable_source", "unexpected_error")
            else:
                raise AssertionError("restricted_projection")
    current()
    check(len(delivered)==1 and set(route_documents.available(staff))==set(access), "changed_shelf")
    return delivered[0], facts


def target():
    from resource_cycle import wk
    path = ROOT/"wiki.json"
    check(wk.private(path) and not path.is_symlink(), "not_private")
    kb = read(path)["kb"]
    check(str(UUID(kb)) == kb and kb != read(ROOT/"kb.json")["kb"], "wrong_target")
    return kb


def fingerprint(plan):
    from catalog.services.retrieval import citation_changes, correction_history, correction_wiki, wiki_delivery
    from catalog.services.academic_reading import digest
    return dict(version=1, projection=digest([target(),plan]), readback=PROOF, build=WIKI_SHA,
                code=[sha(Path(m.__file__)) for m in (citation_changes, correction_history,
                                                       correction_wiki, wiki_delivery)])


def prepare(guard, store):
    from resource_cycle import inactive
    from d2_voice_cycle import resident
    check(inactive() and not resident(guard) and sha(WIKI_BUILD)==WIKI_SHA and
          sha(FOLDER/"companion-native-1798263699962460000/report.json")==PROOF, "wrong_baseline")
    plan, facts = public_case(guard,include_local=True)
    desc = fingerprint(plan)
    check(set(facts)=={"public","registered"} and all(s["old"] and s["active"] and not s["coarse"]
          for s in facts.values()), "missing_history")
    guard()
    DIR.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(DIR)
    seal = freeze(DIR/"selection.json",desc)
    result = dict(seal=seal, statistics=facts, active_links=len(plan["versions"][-1]["links"]),
                  linked_changes=plan["linked"], edge_changes=plan["gaps"], refused=1)
    print(result,freeze(DIR/"preflight.json",result),flush=True)


class Journal:
    def path(self, number, kind):
        desk.verify_directory(DIR)
        check(number in (1,2) and kind in ("intent","verified"), "unsupported_state")
        path = DIR/f"v{number}-{kind}.json"
        check(not path.is_symlink(),"linked_state")
        return path

    def read(self, number, kind):
        path = self.path(number,kind)
        return read(path) if path.is_file() else None

    def put(self, number, kind, receipt):
        freeze(self.path(number,kind),receipt)


class Native:
    def __init__(self, client, slug):
        from catalog.services.retrieval.weknora import ORIGIN
        self.kb = target()
        self.c = client
        check(str(client.session.base_url)==ORIGIN and self.kb!=client.kb
              and slug.startswith("stl-d2-auto-") and len(slug)==36, "wrong_path")
        root = "knowledgebase/"+self.kb+"/wiki/"
        self.slug = slug
        self.base = root+"pages"
        self.page = self.base+"/"+slug
        self.archive = root+"revisions/"+slug
        self.calls = 0

    def private(self):
        c = self.c
        c.guard()
        confinement()
        uid = members(c)
        path = "knowledge-bases/"+self.kb
        info = c.session.get(path).raise_for_status().json()["data"]
        check(info["id"] == self.kb and info["name"] == "STL · 考证草稿（隔离）"
              and info["type"] == "document" and info["creator_id"] == uid and not info.get("summary_model_id")
              and info["indexing_strategy"] == dict(graph_enabled=False,wiki_enabled=True,
                                                    keyword_enabled=False,vector_enabled=False)
              and c.session.get(path+"/shares").raise_for_status().json()["data"]["total"] == 0,
              "not_private")
        c.guard()

    def read(self):
        self.c.guard()
        r = self.c.session.get(self.page)
        if r.status_code == 404:
            return None
        check(r.status_code==200, "read_page")
        return r.json()

    def history(self,n):
        self.c.guard()
        return self.c.session.get(self.archive,params={"version":n}).raise_for_status().json()

    def apply(self, spec, content, n):
        from d2_wiki_revision import MARK
        check(n in (0,1) and spec["slug"]==self.slug and spec["status"]=="draft", "not_owned")
        self.private()
        self.calls += 1
        if n==0:
            response = self.c.session.post(self.base,headers=MARK,json=dict(spec,content=content))
            check(response.status_code==201,"new_draft")
        else:
            response = self.c.session.put(self.page,headers=MARK,
                json=dict(version=n,status="draft",content=content))
            check(response.status_code==200,"edit_draft")
        return response.json()


def deliver(c,config,folder,sample,seal):
    from readonly import g
    from catalog.services.retrieval import wiki_delivery
    from d2_model_probe import usage
    from edition_audit import expected_documents, inventory
    desk.verify_directory(DIR)
    selection = DIR/"selection.json"
    check(not selection.is_symlink() and sha(selection)==seal, "changed_selection")
    offset = (ROOT/"usage.jsonl").stat().st_size
    previous = meter(c)
    old = expected_documents(c,read(ROOT/"manifest.json"),read(ROOT/"phase3-20261224/receipt.json"))
    originals = inventory(c,old,config["embedding"],c.guard)
    plan,_ = public_case(c.guard)
    source = fingerprint(plan)
    check(read(selection)==source, "changed_plan")
    def sender():
        return Native(c,plan["spec"]["slug"])
    def fresh():
        c.guard()
        candidate,_ = public_case(c.guard)
        stamp = fingerprint(candidate)
        check(stamp==source and read(selection)==stamp, "withdrawn")
        check(sample("check"),"health")
        native.private()
        return stamp["projection"]
    native = sender()
    states = []
    writes = 0
    class LostAck(Exception):
        pass
    class BeforeAck(Journal):
        def put(self, number, kind, receipt):
            if number==1 and kind=="verified":
                raise LostAck
            super().put(number,kind,receipt)
    # Discard only the in-process acknowledgement on a first run. The service
    # and the durable intent remain intact. Never repeat an accepted write.
    for attempt in range(5):
        journal = BeforeAck() if not attempt and not Journal().read(1,"intent") else Journal()
        try:
            state = wiki_delivery.advance(plan,journal,native,fresh)
        except LostAck:
            check(native.calls==1 and Journal().read(1,"verified") is None,"wrong_boundary")
            state = "interrupted_before_ack"
        states.append(state)
        log(folder,"delivery",outcome=state,writes=native.calls)
        writes += native.calls
        native = sender()
        if state=="complete":
            break
    check(states[-1]=="complete" and wiki_delivery.advance(plan,Journal(),native,fresh)=="complete"
          and native.calls==0 and writes<=2,"repeated")
    check(previous==meter(c) and not usage(ROOT/"usage.jsonl",offset)
          and inventory(c,old,config["embedding"],c.guard)==originals and sample("final"), "unexpected_delta")
    report = dict(seal=seal, states=states, writes=writes, versions=2, repeat_writes=0, models=0, status="draft",
                  current_links=len(plan["versions"][-1]["links"]), auto_publish=False, production=False,
                  foreground_replay=True, code=sha(Path(__file__)))
    log(folder,"result",receipt=freeze(folder/"report.json",report),**report)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--deliver",metavar="SEAL",help="write only the private, pinned machine draft")
    args=parser.parse_args()
    if args.deliver is None:
        safe(lambda:guarded("correction-compare",prepare))
    else:
        def live():
            check(sha(DIR/"selection.json")==args.deliver, "selection")
            run("adopted-wiki",lambda *a:deliver(*a,args.deliver),program=WIKI_BUILD,pin=WIKI_SHA)
        safe(live)
