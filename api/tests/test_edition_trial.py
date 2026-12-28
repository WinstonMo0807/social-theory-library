from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture
def trial(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))
    from scholar import edition_trial
    return edition_trial


def test_same_question_cannot_return_with_one_changed_word(trial):
    from .test_scholar_trial import samples
    base, variants, _, items = samples()
    batches, labels = trial.prepare_questions(base, variants, [], items)
    assert len(labels)==48 and all(len(b)==24 for b in batches)
    with pytest.raises(ValueError,match="near_duplicate"):
        trial.prepare_questions(base,variants,["Synthetic sample questions number 0"],items)
    with pytest.raises(ValueError,match="near_duplicate"):
        trial.prepare_questions(base,variants,["Alternative phrasing wording for sample 1"],items)


@pytest.mark.parametrize("fault",["identity","plan","omitted","foreign","old_arm"])
def test_receipt_must_bind_both_shards_and_current_routes(trial,monkeypatch,fault):
    plan = {"identity":"r"}
    batches = [{str(24*i+j):"text" for j in range(24)} for i in range(2)]
    expected = {qid:trial.key([]) for batch in batches for qid in batch}
    part = dict(plan="frozen",identity="r",bindings=deepcopy(expected))
    monkeypatch.setattr(trial,"locked",lambda *args:part)
    assert trial.attest(plan,"frozen","stamp",batches)==expected
    if fault=="omitted":
        part["bindings"].pop("32")
    elif fault=="foreign":
        part["bindings"]["foreign"]=part["bindings"].pop("9")
    elif fault=="old_arm":
        part["bindings"]["7"]={"197":trial.key([])}
    else:
        part[fault]="old"
    with pytest.raises(ValueError,match="wrong_bindings"):
        trial.attest(plan,"frozen","stamp",batches)


def test_no_warning_allowed_even_after_host_returns_to_normal(trial):
    levels = iter([1,2,1])
    probe = trial.StrictProbe(level=lambda:next(levels),swap=lambda:trial.Decimal("3822"),released=lambda:True,
                              activity=lambda:(8192,0))
    assert probe.read()==1 and probe.limit==trial.Decimal("4846")
    assert probe.read()=="warning" and probe.reason=="pressure"
    assert probe.read() not in (1,2)


def test_unknown_pressure_or_missing_vm_sample(trial):
    for level,swap in ((None,"1440"), (1,"4847.31"), (4,"10")):
        probe = trial.StrictProbe(level=lambda:level,swap=lambda:trial.Decimal(swap),released=lambda:True,
                                  activity=lambda:None)
        assert probe.read() not in (1,2)


def test_current_study_requires_current_index_both_shards_and_exact_bindings(trial,tmp_path,monkeypatch):
    from scholar import edition_review as review
    monkeypatch.setattr(review,"ROOT",tmp_path)
    batches = [{str(i):"query" for i in range(n,n+24)} for n in (0,24)]
    plan = dict(code="v2",identity="current",batches=["one","two"])
    results = []
    for n,part in enumerate(batches,1):
        folder = tmp_path/str(n)
        folder.mkdir()
        seal = trial.freeze(folder/"seal.json",dict(plan="study",code="v2",binding="bind",
                            number=n,questions=plan["batches"][n-1],identity="current"))
        entries = {qid:[trial.key(["paired-retrieval-1",seal,qid,"now"]),"digest"] for qid in part}
        results.append(trial.freeze(folder/"results.json",dict(seal=seal,entries=entries)))
    def submit(results=results,plan=plan,index="now",binding="bind"):
        return review.complete(plan,"study",binding,batches,results,dict(updatedAt=index))
    assert len(submit())==48
    for bad in ([],results[:1],[results[0]]*2,results[::-1]):
        with pytest.raises(ValueError):
            submit(bad)
    with pytest.raises(ValueError):
        submit(index="previous")
    with pytest.raises(ValueError):
        submit(plan=dict(plan,identity="197"))
    with pytest.raises(ValueError):
        submit(binding="stale")


def test_bibliographic_diagnostics_cannot_assign_relevance(trial):
    from scholar import edition_review as review
    arms = {arm:["doc"] for arm in review.ARMS}
    traces = {arm:(["doc"],["doc"]) for arm in review.ARMS}
    times = {k:1 for k in ("discovery_ms","go_ms","S","W","D","graph_with_proofs")}
    row = dict(refs={"doc":{"edition":"ed"}},tokens=1,times=times,embedding_ms=1,
               route=dict(offers=[],calls=0,pool=["doc"],wall_ms=1),entered=[],warnings={})
    rows = {n:(row,arms,traces) for n in range(48)}
    labels = {n:dict(category="理论原话" if n<46 else "缺证核查",
                     catalogue_hypotheses=["work"] if n<46 else [],parent=None if n<38 or n>=46 else n-38)
                     for n in rows}
    result = review.exposures(rows,labels,[dict(edition="ed",work="work")])
    assert result["primary"]["D2"]["all20"]==38
    assert result["variants"]["A"]["all20"]==8
    assert result["academic_scores"] is result["management_seconds"] is None
    assert result["measures"]["possible_negatives"]==2


def test_work_counts_separate_partial_reading_missing_offers_and_late_losses(trial):
    from scholar import edition_review as review
    docs = list("abcdef")
    items = [dict(edition=d,work=d.upper()) for d in docs]
    row = dict(refs={d:dict(edition=d) for d in docs},entered=["a","c"],
               route=dict(offers=[dict(document=d) for d in "abc"],
                          changes=[dict(entered=d) for d in "ab"]))
    arms = {arm:["e","f"] for arm in review.ARMS}
    arms.update(D=["c","e"],D2=["a","f"])
    traces = {arm:(docs,ids) for arm,ids in arms.items()}
    rows = {i:(row,arms,traces) for i in range(4)}
    labels = {i:dict(parent=0 if i==3 else None,catalogue_hypotheses=list(works))
              for i,works in enumerate(("ABCDE","A","D","AC"))}
    result = review.stratify(rows,labels,items,{"A"})
    assert set(result["by_tier"])=={"all_started","some_started","none_started"}
    assert result["traces"][0]["lost_after_D2"]==1
    assert result["exits"]["base"]==dict(lost_by_C=6,D2_in_top20=2,D2_after_entry=1,
                                         D2_no_entry=1,D2_not_offered=2,
                                         D_in_top20=1,D_after_entry=2,D_not_added=3)
    assert result["exits"]["variants"]["lost_by_C"]==2
    with pytest.raises(ValueError,match="scope"):
        review.stratify(rows,labels,items,{"Z"})


def test_future_grade_requires_a_separate_complete_adjudication(trial,tmp_path):
    import json
    from hashlib import sha256
    from scholar import edition_grade as grade
    from d2_scholar_review import ARMS
    records,traces,cards,labels = {},{},{},{}
    for i in range(48):
        qid = str(i)
        labels[qid] = dict(parent=None if i<40 else str(i-40))
        records[qid] = dict(key=qid,seal="test",arms={a:["d"] for a in ARMS},refs={
            "d":dict(anchor="a",edition="ed",revision="r",segments=[dict(page_number=1,start=0,end=2)])})
        traces[qid] = {a:(["d"],["d"]) for a in ARMS}
        cards[qid] = grade.masked(records[qid],"test")
    def packet(data,review="test-pool"):
        raw=json.dumps(dict(review=review,decisions=data)).encode()
        digest=sha256(raw).hexdigest()
        path=tmp_path/("adjudicated-"+digest+".json")
        path.touch(mode=0o600,exist_ok=False)
        path.write_bytes(raw)
        return digest
    def submit(digest):
        return grade.submit(tmp_path,digest,"test-pool",records,traces,cards,labels,"test")
    # Synthetic unit fixtures only. A personal first reading and a blank template cannot be scored.
    blank = list(cards.values())
    for digest in (None,packet(blank),packet(blank,"different"),packet(blank[:-1])):
        with pytest.raises(ValueError):
            submit(digest)
    votes = deepcopy(blank)
    for vote in votes:
        vote.update(source="human",adjudicated=True,answerable=True)
        vote["candidates"][0].update(role="direct",source="human",relevance_grade=3,review_seconds=8,
             adjudicated=True,page_checked=True,quote_checked=True,conditions_checked=True,attribution_checked=True)
    report = submit(packet(votes))
    assert report["primary"]["positive_questions"]==40 and report["parallel"]["positive_questions"]==8
    votes[0]["candidates"][0]["source"]="machine"
    with pytest.raises(ValueError):
        submit(packet(votes))
