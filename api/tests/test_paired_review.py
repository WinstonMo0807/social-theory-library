from collections import Counter
from pathlib import Path

import pytest


@pytest.fixture
def review(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))
    from scholar import paired_review
    return paired_review


@pytest.mark.parametrize("problem",["plan","binding","companion","results","partial","reversed",
                                    "wrong_total","invented","graded","published","model"])
def test_receipts_must_cover_same_48_questions_and_rankings(review,problem):
    counts = dict(questions=1,unchanged=20,new_points=4,outside_both=2,optional_points=6,
                  early_points=1,late_points=3,lost_points=4,before_points=8,added_points=2,final_points=6)
    ids = {str(i) for i in range(48)}
    source = dict(plan=review.PLAN,binding=review.BINDING,academic_scores=None,results=["one","two"])
    data = dict(source,companion=review.COMPANION,publication=False,extra_model_calls=0,
                counts={k:48*v for k,v in counts.items()},details={q:dict(counts=counts.copy()) for q in ids})
    review.validate(source,data,ids)
    if problem=="partial":
        del data["details"]["2"]
    elif problem=="results":
        source["results"]=data["results"]=["one","one"]
    elif problem=="reversed":
        data["results"]=["two","one"]
    elif problem=="wrong_total":
        data["counts"]["new_points"]+=1
    elif problem=="invented":
        data["details"]["1"]["counts"]["outside_both"]=5
        data["counts"]["outside_both"]+=3
    elif problem=="graded":
        data["academic_scores"]={}
    elif problem=="published":
        data["publication"]=True
    elif problem=="model":
        data["extra_model_calls"]=1
    else:
        data[problem]="different"
    with pytest.raises(ValueError):
        review.validate(source,data,ids)


def test_no_unmasking_one_shard(review,tmp_path,monkeypatch):
    monkeypatch.setattr(review.study,"ROOT",tmp_path)
    monkeypatch.setattr(review.desk,"verify_directory",lambda p:None)
    monkeypatch.setattr(review,"locked",lambda *args:pytest.fail("read too soon"))
    (tmp_path/"1").mkdir()
    for file in ("seal.json","results.json"):
        (tmp_path/"1"/file).write_text("{}")
    with pytest.raises(ValueError,match="both_shards_required"):
        review.read_comparison("exposure","comparison")


def test_reading_replay_binds_the_right_trial_and_restores_it_on_error(review,monkeypatch):
    from scholar.reading_outcomes import source_folder
    original=review.study.trial.ROOT
    assert original==review.study.PREVIOUS and original!=review.study.ROOT
    def compare(exposure,origin):
        assert review.study.trial.ROOT==review.study.ROOT
        if origin!="current":
            raise ValueError("wrong_receipt")
    monkeypatch.setattr(review,"read_comparison",compare)
    row=dict(pilot=False,exposure="e",origin="current")
    assert source_folder(row)==review.study.ROOT
    assert review.study.trial.ROOT==original
    with pytest.raises(ValueError,match="wrong_receipt"):
        source_folder(dict(row,origin="other"))
    assert review.study.trial.ROOT==original
    assert source_folder(dict(pilot=True,exposure=review.panel.EXPOSURE,origin=review.PILOT))==original


def proof(pid,start,end,*,page=1):
    return dict(id=pid,asset="asset",edition="ed",rev="rev",revision="catalog",work="work",
                segments=[dict(page_number=page,start=start,end=end,content_hash="checked")])


def anchor(start,end):
    return dict(proof("ignored",start,end),revision="rev")


def test_joint_mask_hides_origin_deduplicates_and_counts_points_once(review):
    prior = dict(originals={"p":proof("p",0,5),"shared":proof("shared",8,10)})
    extra = dict(originals={"shared":proof("shared",8,10),"u":proof("u",7,13),"v":proof("v",11,14)},
                 suggested=["u"])
    def ticket(qid):
        return review.reading_ticket("salt",qid,{"ed":"catalog"},{"hit":anchor(0,8)},
                                     {"second":anchor(11,13)},prior,extra)
    card,private,points = ticket("q")
    assert points=={"new_points":4,"outside_both":2}
    assert len(private)==len(card["candidates"])==4
    assert Counter(g["added"] for g in private.values())=={"whole":1,"part":1,"none":2}
    assert sum(g["attached"] and g["optional"] for g in private.values())==1
    assert not private.keys() & ticket("variant")[1].keys()
    for c in card["candidates"]:
        assert set(c)=={"id","edition","revision","asset","segments","page_source",
                        "source_revision","role","source","adjudicated"}
        assert c["source"] is c["role"] is None and c["adjudicated"] is False
        assert private[c["id"]]["seed"]==(c["page_source"]["id"]=="u")
    extra["originals"]["shared"]=proof("shared",8,11)
    with pytest.raises(ValueError,match="changed_excerpt"):
        ticket("q")


def test_no_evidence_is_not_a_negative_vote(review):
    item,private,totals=review.reading_ticket("study","q",{}, {}, {}, {"originals":{}},
                                              {"originals":{},"suggested":[]})
    assert item["candidates"]==[] and not private and not any(totals.values())


def test_wrong_catalogue_revision_stops_page_packet(review):
    with pytest.raises(ValueError,match="wrong_source"):
        review.reading_ticket("study","q",{"ed":"old"}, {}, {}, {"originals":{"p":proof("p",1,4)}},
                              {"originals":{},"suggested":[]})


@pytest.mark.parametrize("defect",["missing","foreign","duplicate","individual","robot","unverified",
                                   "duration","wrong_group","extra","missing_quote"])
def test_reading_assessment_cannot_lend_credit_to_rankings(review,defect):
    from scholar import reading_outcomes as outcome

    cards = {"a":dict(assessment="one",candidates=[dict(id=k) for k in ("old","new","part")]),
             "b":dict(assessment="two",candidates=[])}
    def vote(k,role):
        return dict(id=k,role=role,seconds=1.5,**dict.fromkeys(outcome.FIELDS,True))
    submitted = [vote("old","context"),vote("new","counter"),vote("part","direct")]
    decision = dict(question="a",assessment="one",source="human",adjudicated=True,candidates=submitted)
    groups = {k:dict(attached=k=="old",optional=k!="old",seed=k=="part",added=how)
              for k,how in (("old","none"),("new","whole"),("part","part"))}
    votes={"a":decision}
    rows=outcome.judge(cards,groups,votes)
    summary=outcome.summary(set(cards),rows)
    assert summary["review_seconds"]==4.5 and summary["no_excerpts"]==1
    assert summary["questions_by_role"]["additional_whole"]=={"counter":1}
    assert summary["questions_by_role"]["additional_part"]=={"direct":1}
    assert "scores" not in summary and "primary_scores" not in summary
    submitted[0]["page_checked"]=False
    assert outcome.judge(cards,groups,votes)["a"]["roles"]["attached"]=={"unchecked":1}
    if defect=="missing":
        votes.clear()
    elif defect=="foreign":
        decision["assessment"]="another"
    elif defect=="duplicate":
        submitted.append(submitted[0])
    elif defect=="individual":
        decision["adjudicated"]=False
    elif defect=="robot":
        decision["source"]="model"
    elif defect=="unverified":
        submitted[-1]["attribution_checked"]=False
    elif defect=="duration":
        submitted[-1]["seconds"]=float("nan")
    elif defect=="wrong_group":
        groups["new"]["optional"]=False
    elif defect=="extra":
        submitted[-1]["rank"]=1
    elif defect=="missing_quote":
        submitted.pop()
    with pytest.raises(ValueError):
        outcome.judge(cards,groups,votes)
