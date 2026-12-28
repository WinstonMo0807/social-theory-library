"""A disputed attribution may return with a review warning, never as a verified claim."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from catalog.services.research import worksheet_review as review
from .test_ordered_wiki import page, Native, Journal, send


@pytest.fixture
def cycle(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))
    from books import worksheet_cycle
    return worksheet_cycle


def example():
    view,_ = page()
    a,b = view.blocks
    case = dict(reasons=[],voice="未明",hold=False,retrieval_eligible=False,publication_eligible=False)
    return view,a,b,{a:dict(case,reasons=["reported"]),b:case}


def four():
    view,a,b,cases = example()
    original = view.render()
    return [view.render([b]),original,*review.revisions(view,original,cases,{a,b})]


def test_review_preserves_witnesses_and_other_interpretation():
    view,a,b,cases = example()
    _,before,held,returned = [p["draft"] for p in four()]
    assert view.render()["draft"]==before
    assert view.blocks[a] not in held["content"] and view.blocks[b] in held["content"]
    assert all(block in returned["content"] for block in view.blocks.values())
    assert returned["content"].count(review.NOTICE)==1 and "初读引述" in returned["content"]
    assert not returned["retrieval_eligible"] and not returned["publication_eligible"]
    for uid in (a,b):
        assert (dict(before["dependencies"])[uid]==dict(returned["dependencies"])[uid])==(uid==b)


@pytest.mark.parametrize("fault",["held","heading","approved","absent","voice","nothing","all","drift"])
def test_cannot_revive_unavailable_or_altered_page(fault):
    view,a,b,cases = example()
    visible,stored = {a,b},view.render()
    if fault=="held":
        visible.remove(b)
    if fault=="heading":
        cases[a]["hold"]=True
    if fault=="approved":
        cases[b]["publication_eligible"]=True
    if fault=="absent":
        cases.pop(a)
    if fault=="voice":
        cases[a]["voice"]="作者"
    if fault=="nothing":
        cases[a]["reasons"]=[]
    if fault=="all":
        cases[b]["reasons"]=["note"]
    if fault=="drift":
        stored["draft"]["content"]+="改写"
    with pytest.raises(ValueError):
        review.revisions(view,stored,cases,visible)


@pytest.mark.parametrize("lost",[3,4])
def test_stop_after_update_then_reconcile_without_replaying(cycle,lost):
    journal,remote,pages = Journal(),Native(),four()
    for p in pages[:lost-1]:
        send(remote,journal,p)
    remote.interrupt=True
    with pytest.raises(TimeoutError):
        send(remote,journal,pages[lost-1])
    remote.interrupt=False
    assert cycle.reconcile(remote.kb,pages,journal)==lost-1
    cycle.write_series(pages,journal,remote,lambda:None)
    assert cycle.reconcile(remote.kb,pages,journal)==4
    assert cycle.write_series(pages,journal,remote,lambda:None)==["complete","complete"]
    assert [r["content"] for r in remote.rows]==[p["draft"]["content"] for p in pages]


@pytest.mark.parametrize("fault",["lost","fake","orphan","future","old","owner","content"])
def test_no_new_send_on_unconfirmed_or_foreign_prefix(cycle,fault):
    j,r,pages = Journal(),Native(),four()
    for p in pages[:2]:
        send(r,j,p)
    if fault=="lost":
        j.entries.pop((2,"verified"))
    if fault=="fake":
        j.entries[3,"intent"]=j.entries[2,"intent"]
    if fault=="orphan":
        j.entries[4,"verified"]=j.entries[2,"verified"]
    if fault=="future":
        j.entries[5,"intent"]={}
    if fault=="old":
        j.entries[1,"intent"]["proof"]="changed"
    if fault=="owner":
        j.entries[2,"verified"]["page"]="changed"
    if fault=="content":
        pages[3]["draft"]["content"]+="?"
    with pytest.raises(RuntimeError):
        cycle.reconcile(r.kb,pages,j)


def test_conditional_put_only_and_no_conflict_retry(cycle):
    client = object.__new__(cycle.ReviewClient)
    client.pages = four()
    spec = client.pages[0]["spec"]
    client.slug, client.page, client.calls = spec["slug"], "only-this-page", 0
    sends = []
    def put(path,headers,json):
        sends.append((path,json))
        return SimpleNamespace(status_code=409)
    client.c = SimpleNamespace(session=SimpleNamespace(put=put))
    client.private = client.recheck = lambda:None
    content = client.pages[2]["draft"]["content"]
    for n in (0,1,True,3,4):
        with pytest.raises(RuntimeError):
            client.apply(spec,content,n)
    with pytest.raises(RuntimeError,match="revision_conflict"):
        client.apply(spec,content,2)
    assert sends==[(client.page,dict(content=content,version=2,status="draft"))]


@pytest.mark.parametrize("drift",["selection","baseline","stages","sizes","publication","code","extra"])
def test_only_shelf_heads_can_change_on_offline_reconciliation(cycle,drift):
    from books.verify_worksheet_cycle import unchanged_projection
    previous = dict(selection="private",source="source",knowledge="knowledge",layout="layout",
                    stages=["v1","v2","v3","v4"],baseline={"journal":"old"},publication=False,
                    sizes=[15,51,50,51],code=["review"])
    current = dict(previous,source="new",knowledge="new_graph",layout="new_layout")
    assert not unchanged_projection(previous,previous)
    assert unchanged_projection(previous,current)
    with pytest.raises(RuntimeError,match="changed_projection"):
        unchanged_projection(previous,dict(current,**{drift:"changed"}))


def test_history_is_read_only_and_checks_all_versions(cycle):
    driver = cycle.driver()
    assert "for(const version of [3,2,1])" in driver and "job.lengths[version-1]" in driver
    assert "page.version===4" in driver and "visible.includes(job.warning)" in driver
    assert "&& u.pathname===search)return route.continue()" not in driver
    assert "if(u.origin!==base)" in driver and "refresh++;return route.abort()" in driver


def test_annotation_requires_full_history_and_its_own_link_count(cycle,tmp_path,monkeypatch):
    import json
    from books import verify_worksheet_cycle as audit

    monkeypatch.setattr(audit,"FOLDER",tmp_path)
    folder=tmp_path/"annotation-vue-test"
    folder.mkdir(mode=0o700)
    page=dict(readerMatch=True,links=132,draft=True,notice=True,rows=11,automatic=11,
              manual=0,active=1,checks=[True]*10)
    state=dict(login=1,authStatus=200,refresh=0,blocked=0,external=0,errors=0,uiErrors=0)
    rows=[dict(stage="selected",seal="s",directory=folder.name),
          dict(stage="headroom",samples=[1]*5)]
    for stage,value in (("start",{}),("login",{}),("wikiDraft",page),("state",state)):
        rows.append(dict(stage=stage,response=dict(ok=True,value=value)))
    rows.extend([dict(stage="verified",versions=11,urls=132),
                 dict(stage="shutdown",inactive=True,restored="original"),
                 dict(stage="complete",seal="s",production=False,models=0,versions=11)])
    def replay(links):
        (folder/"steps.jsonl").write_text("".join(json.dumps(dict(row,at=i))+"\n"
                                                 for i,row in enumerate(rows)))
        return audit.evidence(folder,"s","vue",annotation=True,links=links)
    with (folder/"resource.jsonl").open("w") as f:
        for phase in ("A_before","B","A_after"):
            for _ in range(6):
                services=[dict(name=str(i),state="ready" if phase=="B" else "stopped",rss=1)
                          for i in range(7)]
                print(json.dumps(dict(phase=phase,services=services,metrics=dict(memory=0,swap=0))),file=f)
    assert replay(132)["observations"]==18
    with pytest.raises(RuntimeError,match="wrong_history"):
        replay(127)
    page["checks"].pop()
    with pytest.raises(RuntimeError,match="wrong_history"):
        replay(132)
