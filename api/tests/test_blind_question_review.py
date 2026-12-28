"""Isolated operator-only comparison; no human labels are fabricated in the live archive."""
from pathlib import Path
from uuid import uuid4

import pytest

from .test_academic_review import material, local_test_modules


@pytest.fixture
def selected(material,tmp_path,monkeypatch):
    import blind_review as panel
    base=tmp_path/"private"
    base.mkdir(mode=0o700)
    (base/"scholar-trial-4").mkdir(mode=0o700)
    monkeypatch.setattr(panel,"BASE",base)
    src=material[0].source
    scope={str(uuid4()):"held" for _ in range(57)}
    scope[src["edition"]]=src["revision"]
    monkeypatch.setattr(panel,"edition_scope_records",lambda statuses:[(k,v,None) for k,v in scope.items()])
    packet=dict(scope=dict(scope),items=[],prompts={})
    refs={}
    for i in range(48):
        q="q"+str(i)
        packet["prompts"][q]="重复文字" if i<2 else "问题"+str(i)
        candidates=[]
        for j in range(3 if i==0 else 1):
            uid=f"ref{i}-{j}"
            anchor=str(uuid4())
            c=dict(id=uid,edition=src["edition"],source_revision=src["revision"],anchor=anchor,
                   revision=src["rev"],asset=src["asset"],segments=[[1,0,5]],
                   checksum="matching",segment_hashes=["piece"])
            candidates.append(c)
            refs[anchor]=dict(anchor_id=anchor,work_id=src["work"],document_revision_id=c["revision"],
                    edition_id=c["edition"],asset_id=c["asset"],content_hash=c["checksum"],
                    exact="核回"+uid,segments=[dict(page_number=1,start=0,end=5,content_hash="piece")])
        packet["items"].append(dict(question=q,candidates=candidates))
    def read(filename, expected):
        assert filename=="scholar-trial-4/desk.json" and expected==panel.SCHOLAR_THEORY
        return packet
    monkeypatch.setattr(panel,"read",read)
    monkeypatch.setattr(panel,"current_source_locators",lambda rows,statuses:
                        {r["anchor_id"]:refs[r["anchor_id"]] for r in rows})
    return panel,packet,refs,scope


def send(panel,actor,i,**kw):
    return panel.open_item(actor,dict(op="researchDesk",blind=True,index=i,study="scholar_theory",
                                      **dict({"byQuestion":True},**kw)))


def rate(panel,user,i,role="direct",**kw):
    result=send(panel,user,i)
    return send(panel,user,i,decision=dict(id=result["id"],seconds=7,role=role,
                **dict(dict.fromkeys(panel.CHECKS,True),**kw)))


def test_timing_is_private_optional_and_latest_only(selected,admin_user,monkeypatch):
    import json
    p,_,_,_=selected
    rate(p,admin_user,0)
    timed=rate(p,admin_user,1,measuredMs=2710)["questionProgress"]
    assert (timed["measuredMs"],timed["timed"],timed["completed"])==(2710,1,2)
    rate(p,admin_user,2,measuredMs=7000)
    # A reply was lost. Retrying the same measurement must not append a second time.
    state=rate(p,admin_user,1,measuredMs=2710)["questionProgress"]
    assert (state["measuredMs"],state["timed"],state["completed"])==(9710,2,3)
    assert "measuredMs" not in send(p,admin_user,3)["questionProgress"]
    assert all("measuredMs" not in c for c in state["peers"])
    rate(p,admin_user,1)
    row=send(p,admin_user,1)["questionProgress"]
    assert (row["measuredMs"],row["timed"],row["completed"])==(7000,1,3)
    receipt,=p.BASE.glob("first-read-*.jsonl")
    rows=list(map(json.loads,receipt.read_text().splitlines()))
    assert [r.get("measuredMs") for r in rows]==[None,2710,7000,None]
    assert all(r["seconds"]==7 and not r["adjudicated"] for r in rows)
    with monkeypatch.context() as patch:
        patch.setattr(p,"digest",lambda _: "e"*64)
        other=send(p,admin_user,1)["questionProgress"]
        assert other["completed"]==0 and "measuredMs" not in other
    rows[-1]["measuredMs"]=7001
    receipt.write_text(json.dumps(rows[-1])+"\n")
    with pytest.raises(ValueError):
        send(p,admin_user,1)


def test_timing_never_substitutes_checks_or_changes_other_modes(selected,admin_user):
    p,_,_,_=selected
    for bad in (True,0,-1,7001,1.2,"10",None,{}):
        with pytest.raises(ValueError):
            rate(p,admin_user,0,measuredMs=bad)
    with pytest.raises(ValueError):
        rate(p,admin_user,0,measuredMs=5,attribution_checked=False)
    with pytest.raises(ValueError):
        send(p,admin_user,0,byQuestion=False,decision=dict(id="ref0-0",seconds=7,measuredMs=123,
             role="direct",**dict.fromkeys(p.CHECKS,True)))
    assert not list(p.BASE.glob("first-read-*.jsonl"))


def test_live_progress_and_no_earlier_disclosure(selected,admin_user):
    p,packet,refs,scope=selected
    assert "questionProgress" not in send(p,admin_user,0,byQuestion=False)
    assert send(p,admin_user,0)["questionProgress"]==dict(total=3,completed=0,pending=1,peers=[])
    rate(p,admin_user,0,"qualifies",attribution_checked=False)
    assert send(p,admin_user,1)["questionProgress"]==dict(total=3,completed=1,pending=2,peers=[])
    state=rate(p,admin_user,1)["questionProgress"]
    assert state["completed"]==2 and state["pending"]==2
    choice,=state["peers"]
    assert choice["label"]=="限定，待核归属"
    linked=send(p,admin_user,1,peer=dict(index=0,id=choice["id"],base="ref0-1"))
    assert linked["peer"]["exact"]=="核回ref0-0" and linked["exact"]=="核回ref0-1"
    assert set(linked["peer"])=={"exact","title","pages","url","id"}
    assert not linked["saved"] and "score" not in str(linked)
    rate(p,admin_user,0,"counter")
    assert send(p,admin_user,1)["questionProgress"]["peers"][0]["label"]=="反证，四项已核"
    assert rate(p,admin_user,2)["questionProgress"]["pending"] is None
    receipt,=p.BASE.glob("first-read-*.jsonl")
    assert len(receipt.read_bytes().splitlines())==4 and "核回" not in receipt.read_text()


@pytest.mark.parametrize("case",["cross","wrong_base","unknown","same","not_mine","bool_index","out_of_range",
                                 "not_reviewed","one_unread","with_vote","no_opt_in","with_rank","changed","revoked"])
def test_deny_mixed_receipts_and_stale_peer(selected,admin_user,reader_user,case,monkeypatch):
    p,packet,refs,scope=selected
    if case!="not_reviewed":
        rate(p,admin_user,0)
    if case!="one_unread":
        rate(p,admin_user,1)
    rate(p,admin_user,3)
    other=dict(base="ref0-1",id="ref0-0",index=0)
    data=dict(peer=other)
    if case=="cross": other.update(index=3,id="ref1-0")
    if case=="wrong_base": other["base"]="ref0-0"
    if case=="unknown": other["id"]="missing"
    if case=="same": other.update(index=1,id="ref0-1")
    if case=="not_mine": monkeypatch.setattr(p,"digest",lambda _: "e"*64)
    if case=="bool_index": other["index"]=False
    if case=="out_of_range": other["index"]=5000
    if case=="with_vote": data["decision"]={}
    if case=="no_opt_in": data["byQuestion"]=False
    if case=="with_rank": other["score"]=3
    if case=="changed": refs[packet["items"][0]["candidates"][0]["anchor"]]["content_hash"]="stale"
    if case=="revoked": scope.pop(next(iter(scope)))
    with pytest.raises(PermissionError):
        send(p,reader_user,1,**data)
    receipt,=p.BASE.glob("first-read-*.jsonl")
    before=receipt.read_bytes()
    with pytest.raises(ValueError):
        send(p,admin_user,1,**data)
    assert receipt.read_bytes()==before


def test_no_unsealed_study(selected,admin_user):
    p,_,_,_=selected
    with pytest.raises(ValueError):
        p.open_item(admin_user,dict(study="scholar_inquiry",byQuestion=True))


def as_page(book,*spans):
    ref=book.evidence(spans)
    return dict(page_source=ref,edition=ref["edition"],source_revision=ref["revision"],
                revision=ref["rev"],asset=ref["asset"],segments=[list(s) for s in spans])


@pytest.fixture
def originals(material,monkeypatch,admin_user):
    import blind_review as panel
    import context_desk
    monkeypatch.setattr(context_desk,"guard",lambda:lambda:None)
    book=material[0]
    left=as_page(book,(1,0,6),(2,0,5))
    right=as_page(book,(2,1,6))
    statuses=panel.access_for(panel.citation_reader(admin_user))
    return panel,book,left,right,statuses


def test_sparse_read_combines_only_the_current_pair(originals,monkeypatch):
    from catalog.services.research import selection_readings as selections
    panel,book,left,right,statuses=originals
    calls=[]
    original=selections._read_pages
    def observe(item,access,numbers,check):
        calls.append(set(numbers))
        return original(item,access,numbers,check)
    monkeypatch.setattr(selections,"_read_pages",observe)
    opened=panel.question_pages([left,right],statuses)[left["edition"]]
    assert calls==[{1,2}]
    for item in (left,right):
        ref=panel.page_bound(item,statuses,opened=opened)
        assert ref==panel.page_bound(item,statuses)
        assert ref["exact"]=="\n".join(book.verify(item["page_source"]))
    second=panel.question_pages([right],statuses)[left["edition"]]
    assert calls==[{1,2},{2}] and second is not opened
    with pytest.raises(ValueError,match="unbound_page"):
        panel.page_bound(left,statuses,opened=second)


@pytest.mark.parametrize("what",["work","asset","revision","rev","offset","checksum","label","page_id",
                                "boolean_page","zero","high","bad_type","segment"])
def test_sparse_changed_evidence_denied(originals,what):
    panel,book,left,right,statuses=originals
    ref=right["page_source"]
    last=ref["segments"][0]
    if what in ("work","asset","revision","rev"):
        ref[what]=str(uuid4())
        if what!="work":
            right[dict(asset="asset",revision="source_revision",rev="revision")[what]]=ref[what]
    elif what in ("boolean_page","zero","high"):
        right["segments"][0][0]=last["page_number"]=dict(boolean_page=True,zero=0,high=100000)[what]
    elif what in ("offset","bad_type"):
        right["segments"][0][1]=last["start"]=True if what=="bad_type" else 0
    elif what=="segment":
        right["segments"][0][2]+=1
    else:
        last[dict(checksum="content_hash",label="printed_label",page_id="page_id")[what]]="old"
    with pytest.raises(ValueError):
        opened=panel.question_pages([left,right],statuses)
        panel.page_bound(right,statuses,opened=opened[right["edition"]])


def test_sparse_withdrawal_between_calls_and_changed_text(originals,monkeypatch):
    from catalog.services import academic_reading
    from django.core.exceptions import ValidationError
    from catalog import models
    from django.core.exceptions import ObjectDoesNotExist
    panel,book,left,right,statuses=originals
    opened=panel.question_pages([left],statuses)[left["edition"]]
    with pytest.raises(ObjectDoesNotExist):
        panel.page_bound(left,(),opened=opened)
    with pytest.raises(ValidationError):
        models.RevisionPage.objects.filter(document_revision_id=left["revision"],page_number=1).update(text="changed")
    # Simulate inconsistent bytes during the read without altering an immutable page.
    digest=academic_reading.digest
    with monkeypatch.context() as patch:
        patch.setattr(academic_reading,"digest",lambda value:digest(value+"x") if value==book.pages[0].text else digest(value))
        with pytest.raises(ValueError,match="page_integrity"):
            panel.question_pages([left,right],statuses)
    assert models.Asset.objects.filter(pk=left["asset"]).update(access_status="private")==1
    with pytest.raises((ObjectDoesNotExist,ValueError)):
        panel.page_bound(left,statuses,opened=opened)


def test_fifth_stays_closed_until_bound_and_keeps_queues_separate(tmp_path,monkeypatch):
    import json
    from hashlib import sha256
    import blind_review as p
    import context_desk
    monkeypatch.setattr(p,"BASE",tmp_path)
    monkeypatch.setattr(context_desk,"BASE",tmp_path)
    root=tmp_path/"scholar-trial-5"
    job=tmp_path/"scheduled-fifth"
    for folder in (job,root,root/"1",root/"2",tmp_path/"artifacts"):
        folder.mkdir(mode=0o700)

    def put(path,body):
        raw=json.dumps(body,sort_keys=True,ensure_ascii=False).encode()
        path.write_bytes(raw)
        path.chmod(0o600)
        return sha256(raw).hexdigest()
    state=dict(phase="batch2")
    put(job/"progress.json",state)
    with pytest.raises(ValueError):
        p.select_queue("scholar_inquiry",["public"])
    texts=["核查问题"+str(i) for i in range(48)]
    prompts={p.digest(["trial-2",t]):t for t in texts}
    plan=dict(code="p",identity="i",batches=["a","b"])
    monkeypatch.setattr(p,"FIFTH_PLAN",put(root/"plan.json",plan))
    for n,k in enumerate(("first","second"),1):
        seal=put(root/str(n)/"seal.json",dict(plan=p.FIFTH_PLAN,binding=p.FIFTH_BINDING,
            number=n,code="p",identity="i",questions=plan["batches"][n-1]))
        state[k]=put(root/str(n)/"results.json",dict(seal=seal,
            entries=dict.fromkeys(list(prompts)[24*(n-1):24*n],["opaque","opaque"])))
    common=dict(plan=p.FIFTH_PLAN,binding=p.FIFTH_BINDING,
                results=[state["first"],state["second"]],academic_scores=None)
    state["comparison"]=put(root/"comparison.json",dict(common,companion=p.FIFTH_COMPANION,
                            details=dict.fromkeys(prompts),publication=False))
    scope={str(i):"v" for i in range(58)}
    monkeypatch.setattr(p,"edition_scope_records",lambda statuses:[(k,v,None) for k,v in scope.items()])
    packets={}
    for k in ("desk","outside","reading"):
        candidates=[dict(question=q,candidates=[dict(id=k+q,edition="0",source_revision="v")]) for q in prompts]
        name=k if k!="reading" else "reading-"+state["comparison"]
        packets[k]=put(root/(name+".json"),dict(scope=scope,prompts=prompts,items=candidates))
    state["packet"]=packets.pop("reading")
    state["exposure"]=put(root/"exposure.json",dict(common,review="r",**packets))
    receipt=dict(exposure=state["exposure"],origin=state["comparison"],packet=state["packet"],
                 pilot=False,publication=False,academic_scores=None)
    state["receipt"]=uid=p.digest(receipt)
    put(tmp_path/"artifacts"/(uid+".json"),dict(key=uid,digest=uid,body=receipt))
    state["requirements"]=put(root/"requirements-review.json",dict(questions=dict.fromkeys(prompts),review="r"))
    state["phase"]="requirements"
    put(job/"progress.json",state)
    with pytest.raises(ValueError):
        p.select_queue("scholar_inquiry",["public"])
    state["phase"]="read"
    put(job/"progress.json",state)
    stamps=set()
    for name,kind in p.FIFTH.items():
        groups={}
        stamp,queue,_=p.select_queue(name,["public"],groups=groups)
        stamps.add(stamp)
        assert len(queue)==len(groups)==48 and queue[0][0]==texts[0]
        assert all(c["id"].startswith(kind) for _,c in queue)
    assert len(stamps)==3
    scope.pop("0")
    with pytest.raises(ValueError):
        p.select_queue("scholar_inquiry",["public"])
    scope["0"]="v"
    state["second"]=state["first"]
    put(job/"progress.json",state)
    with pytest.raises(ValueError):
        p.select_queue("scholar_inquiry",["public"])
