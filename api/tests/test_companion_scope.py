from pathlib import Path

import pytest


@pytest.fixture
def scope(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root / sub))
    from scholar import companion_scope
    return companion_scope


WORKS = {"a":"A","a2":"A","b":"B","c":"C"}


def path(seed=False, optional=True, attached=False, added="whole"):
    return dict(seed=seed, optional=optional, attached=attached, added=added)


def test_one_unseen_work_with_two_different_selections_is_one_pair(scope):
    rows = [("r","b",path(True)),("r2","b",path(added="part")),("r3","c",path()),
            ("r4","a2",path()),("r5","a",path(added="none"))]
    c = scope.classify({"A","B"},{"a"},rows,WORKS)
    assert c["target"]==4 and c["target_seed"]==1 and c["target_linked"]==3
    assert c["other"]==c["mixed"]==c["missing_also_in_supplement"]==1
    assert c["another_edition"]==1 and c["same_edition"]==1 and c["outside_top_works"]==3
    assert c["added_work_pairs"]==2 and c["excerpts"]==5 and c["missing"]==1


def test_already_attached_does_not_count_as_extra(scope):
    c = scope.classify({"A"},{"b"},[("x","a",path(attached=True)),
                       ("x2","a",path(optional=False,attached=True))],WORKS)
    assert c["attached_only"]==c["shared"]==c["empty"]==1
    assert not c["excerpts"] and not c["missing_also_in_supplement"]


def test_control_has_no_target_or_negative_label(scope):
    c = scope.classify(set(),{"b"},[("x","b",path())],WORKS)
    assert c["unlabelled"]==c["control"]==1 and c["target"]==c["other"]==0


@pytest.mark.parametrize("rows",[
    [("a","b",path()),("a","c",path())],
    [("a","d",path())], [("a","b",path(optional=False))],
    [("a","a",path(True,False,True))], [("a","b",path(added="maybe"))],
    [("a","b",path(attached=1))]])
def test_invalid_provenance_is_rejected(scope,rows):
    with pytest.raises(ValueError):
        scope.classify({"A"},{"b"},rows,WORKS)


def fixture(scope):
    labels, cards, records, groups, traces = {}, {}, {}, {}, {}
    for q,books,tier in [("q",["A"],"all_started"),("z",["B"],"none_started"),
                         ("m",["A","B"],"some_started"),("v",["A"],"all_started"),("n",[],None)]:
        labels[q] = dict(category="学术史" if books else "缺证核查",
                         catalogue_hypotheses=books,parent="q" if q=="v" else None)
        uid = scope.key([q,"one"])
        groups[uid] = path()
        c = dict(id=uid,edition="a",page_source=dict(id="one",edition="a"))
        cards[q] = dict(assessment=q,candidates=[c])
        records[q] = dict(refs={"t":dict(edition="a")},arms={"C":["t"]})
        if books:
            traces[q] = dict(tier=tier,form="variants" if q=="v" else "base",
                             work_count=len(books),missing=int("B" in books))
    return cards,groups,labels,records,WORKS,{"A"},dict(traces=traces)


def test_strata_keep_pairs_and_empty_controls_separate(scope):
    c = scope.aggregate(*fixture(scope))
    assert c["all"]["questions"]==5 and c["base"]["questions"]==3
    assert c["base"]["excerpts"]==3 and c["base"]["target_only"]==2
    assert c["some_started"]["missing"]==c["none_started"]["other_only"]==1
    assert c["variants"]["questions"]==c["controls"]["unlabelled"]==1


@pytest.mark.parametrize("err",["drift","identity","hidden","parent","rank","edition"])
def test_no_join_under_drift(scope,err):
    data = fixture(scope)
    cards,groups,labels,records,_,_,depth = data
    if err=="drift":
        depth["traces"]["q"]["tier"]="none_started"
    elif err=="identity":
        cards["q"]["candidates"][0]["page_source"]["id"]="bad"
    elif err=="hidden":
        groups["secret"] = path()
    elif err=="parent":
        labels["v"]["parent"]="z"
    elif err=="rank":
        records["q"]["arms"]["C"]=[]
    else:
        cards["q"]["candidates"][0]["edition"]="b"
    with pytest.raises(ValueError):
        scope.aggregate(*data)
