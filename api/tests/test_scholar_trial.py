from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def imports(monkeypatch):
    root=Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))


def samples():
    from d2_scholar_plan import MIX, VERSIONS
    rows = []
    for category,n in MIX.items():
        for i in range(n):
            target = "-" if category=="缺证核查" else "1,2"
            rows.append(f"{category}\t{target}\tSynthetic sample question number {len(rows)}")
    variants = [f"{n}\tAlternative wording for sample {n}" for n in VERSIONS]
    return "\n".join(rows),"\n".join(variants),[],[dict(work="w"),dict(work="w")]


def test_paired_labels_and_titles_never_in_runner_payload():
    from d2_scholar_plan import key, questions
    batches,review = questions(*samples())
    assert len(review)==48 and [len(b) for b in batches]==[24,24]
    for i,b in enumerate(batches):
        for qid,text in b.items():
            assert key(["trial-2",text])==qid and type(text) is str
            label=review[qid]
            assert label["human_grades"] is None
            assert label["catalogue_hypotheses"]==([] if label["category"]=="缺证核查" else ["w"])
            if label["parent"]:
                assert label["parent"] in batches[1-i]
    assert sum(not v["parent"] for v in review.values())==40


@pytest.mark.parametrize("bad",["variant","base","repeat","missing"])
def test_exclude_opened_questions_and_wrong_pairs(bad):
    from d2_scholar_plan import questions
    text,variants,prior,items=samples()
    if bad=="base":
        prior.append("synthetic sample-question number 1!")
    if bad=="variant":
        prior.append("Alternative WORDING, for sample 1")
    if bad=="repeat":
        variants=variants.replace("3\t","1\t",1)
    if bad=="missing":
        variants=variants.splitlines()[0]
    with pytest.raises(ValueError):
        questions(text,variants,prior,items)


def test_registration_requires_the_complete_reviewed_provider_revision():
    import d2_scholar_plan as plan
    before = {"other":"locked", str(plan.GRAPH):plan.OLD_GRAPH, **plan.OLD_RETRIEVAL}
    previous = {**before, str(plan.GRAPH):plan.CURRENT_GRAPH}
    current = {**previous, **plan.CURRENT_RETRIEVAL}
    plan.check_history(before, previous, plan.OLD_PROVIDER)
    plan.check_history(before, current, plan.CURRENT_PROVIDER)
    for mixed in [previous, dict(current,other="new"), {**current,str(plan.GRAPH):plan.OLD_GRAPH},
                  *({**current,k:v} for k,v in plan.OLD_RETRIEVAL.items())]:
        with pytest.raises(ValueError):
            plan.check_history(before, mixed, plan.CURRENT_PROVIDER)
    for wrong in [None, "unknown", plan.OLD_PROVIDER]:
        with pytest.raises(ValueError):
            plan.check_history(before, current, wrong)
    with pytest.raises(ValueError):
        plan.check_history({**before,plan.SEARCH:"unexpected"}, current, plan.CURRENT_PROVIDER)


def test_only_explicit_graph_revision_allowed():
    from d2_scholar_plan import check_history, GRAPH, OLD_GRAPH, CURRENT_GRAPH
    before={"a":"old",str(GRAPH):OLD_GRAPH}
    after={"a":"old",str(GRAPH):CURRENT_GRAPH}
    check_history(before,after)
    for bad in [before,dict(after,a="changed"),dict(after,b="another")]:
        with pytest.raises(ValueError):
            check_history(before,bad)


@pytest.mark.parametrize("levels,allowed", [([2]*5,False),([2,2,1,2,2],False),
                                          ([2,1,1,4],False),([1,0],False),([2,1,2,1,2],True)])
def test_no_service_start_without_headroom(levels,allowed):
    from d2_scholar_trial import headroom
    from unittest.mock import Mock
    guard=Mock()
    def run():
        headroom(lambda:None,guard,iter(levels).__next__,lambda _:None)
    if allowed:
        run()
        guard.log.assert_not_called()
    else:
        with pytest.raises(InterruptedError):
            run()
        guard.log.assert_called_once()


def test_cannot_release_partial_or_reordered_runs(tmp_path,monkeypatch):
    import d2_scholar_review as r
    monkeypatch.setattr(r,"ROOT",tmp_path)
    batches=[{str(i):"q" for i in range(n,n+24)} for n in (0,24)]
    plan={"batches":["a","b"],"code":"c"}
    identity={"index":{"updatedAt":"f"}}
    results=[]
    for i,b in enumerate(batches,1):
        folder=tmp_path/str(i)
        folder.mkdir()
        seal=r.freeze(folder/"seal.json",dict(plan="x",code="c",binding="j",number=i,
                      questions=plan["batches"][i-1],identity=r.key(identity)))
        entries={q:[r.key(["paired-retrieval-1",seal,q,"f"]),"sig"] for q in b}
        results.append(r.freeze(folder/"results.json",dict(entries=entries,seal=seal)))
    def validate(stamps):
        return r.complete(plan,"x","j",batches,identity,stamps)
    assert len(validate(results))==48
    for broken in (results[:1],results[:1]*2,results[::-1]):
        with pytest.raises(ValueError):
            validate(broken)
    batches[0].pop("0")
    with pytest.raises(ValueError):
        validate(results)


def test_originals_only_and_no_extra_unrecorded_rerank():
    from d2_scholar_review import key, stages
    ids={k:[] for k in ("s_sparse","s_dense","s_contextual","original","native_dense",
                         "patched","dense","S_pool","native","W_pool","D_pool")}
    ids["W_pool"]=list("abcdefghi")
    extra=dict(pool=list("abcdefghj"),offers=[dict(document="j")],calls=1,
               top=["j"],changes=[dict(entered="j",displaced="i")])
    row=dict(route=extra,arms={a:["a"] for a in "ABCD"},ids=ids,entered=[])
    digest=key(extra["offers"])
    arms,trace=stages(row,digest)
    assert trace["D2"][0]==arms["D2"]==["j"]
    for patch in (dict(calls=2),dict(pool=list("jbcdefgha")),dict(offers=[]),dict(changes=[])):
        with pytest.raises(ValueError):
            stages(dict(row,route=dict(extra,**patch)),digest)


def test_masking_and_direct_evidence_losses_are_not_work_hits():
    from d2_scholar_review import ARMS, masked, report
    from d2_scholar_plan import questions
    _,labels=questions(*samples())
    records,traces,cards,votes={},{},{},{}
    ref=dict(anchor="evidence",edition="edition",revision="rev",segments=[dict(page_number=2,start=0,end=8)])
    for qid,label in labels.items():
        records[qid]=dict(key=qid,seal="lock",arms={a:(["d"] if a=="A" else []) for a in ARMS},
                          refs={"d":ref})
        traces[qid]={a:(["d"] if a!="C" else [],["d"] if a in ("A","D") else []) for a in ARMS}
        cards[qid]=masked(records[qid],"lock")
        assert not set(cards[qid]) & {"parent","arms","category","catalogue_hypotheses"}
        vote=deepcopy(cards[qid])
        positive=label["category"]!="缺证核查"
        vote.update(source="human",adjudicated=True,answerable=positive)
        vote["candidates"][0].update(role="direct" if positive else "unrelated",source="human",
            relevance_grade=3 if positive else 0,review_seconds=11,adjudicated=True,page_checked=True,
            quote_checked=True,conditions_checked=True,attribution_checked=True)
        votes[qid]=vote
    def run():
        return report(records,traces,cards,labels,votes,"lock")
    result=run()
    assert result["primary"]["positive_questions"]==38 and result["parallel"]["positive_questions"]==8
    assert result["primary"]["states"]["negative_control"]==2
    outcomes=next(iter(result["direct_evidence_in_pool"].values()))
    assert outcomes["A"]["first_direct"]==1 and outcomes["B"]["proposed"] and not outcomes["B"]["shortlist"]
    assert not outcomes["C"]["proposed"] and outcomes["D"]["shortlist"] and not outcomes["D"]["first_direct"]
    first=next(iter(votes))
    real=votes[first]
    for wrong in [dict(real,source="machine"),dict(real,candidates=[]),dict(real,answerable=False)]:
        votes[first]=wrong
        with pytest.raises(ValueError):
            run()
    votes.pop(first)
    with pytest.raises(ValueError):
        run()
