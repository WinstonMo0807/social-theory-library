"""Refresh only exact, still-authorized chapter comparisons."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from books import renew_arguments as r
    return r


def reports(t):
    shared = dict(register="before", scope={"source":"before"}, model=t.MODEL,
                  publication=False, academic_acceptance=None)
    base = dict(shared, opening="pilot", summary={"cases":2},
                requests={"2":["w2", "a", "b"], "35":["w35", "c", "d"]})
    row = dict(window="w2", originals=["first", "other"],
               links=[dict(index=1, predicate="opposes", links=["n1","n2"])])
    old = dict(shared, version="all", plan=t.key(base), books={"a":[row]},
               holds={"35":["d","incomplete"]})
    staged = dict(base, control=t.key(old), requests={"2":["w2","p","q"],"35":["w35","r","s"]})
    new = {}
    for e, w in [("a", "w2"), ("b", "w35")]:
        new[e] = [dict(row, window=w, steps=[["a","b"],["c"]],
                       decisions=[[[1,"反证","修正","作用有分歧"]], [[1,"待核",None,"待核"]]], links=[])]
    current = dict(shared, version="staged", plan=t.key(staged), books=new, holds={})
    return old, current, base, staged


@pytest.mark.parametrize("allowed", [{"2":"a"}, {"35":"b"}, {"2":"a", "35":"b"}])
def test_replay_preserves_history_cuts_stale_cards_and_separates_truncation(trial, allowed):
    t = trial
    old, current, base, staged = reports(t)
    original = deepcopy((old, current, base, staged))
    t.paired(old, current, base, staged)
    args = allowed, "new register", {"source":"after"}, ["current program"]
    p, a = t.snapshot(old, base, *args)
    q, b = t.snapshot(current, staged, *args, control=t.key(a))
    t.paired(a,b,p,q)
    assert a["holds"] == ({"35":["d","incomplete"]} if "35" in allowed else {})
    assert a["books"] == (old["books"] if "2" in allowed else {})
    assert b["books"] == {ed:current["books"][ed] for ed in allowed.values()}
    assert q["requests"].keys() == p["requests"].keys() == allowed.keys()
    assert b["replay_of"] == t.key(current) and p["prior_plan"] == t.key(base)
    assert b["counts"]["sentences"] == 2*len(allowed)
    assert b["counts"]["calls"] == 3*len(allowed)
    assert b["counts"]["expanded"] == b["counts"]["disputed"] == len(allowed)
    assert t.snapshot(current, staged, *args, control=t.key(a)) == (q,b)
    assert (old, current, base, staged) == original


@pytest.mark.parametrize("wrong", [{}, {"2":"b"}, {"2":"a","35":"a"}, {"0":"missing"}])
def test_reject_empty_selection_and_wrong_edition(trial, wrong):
    _, current, _, staged = reports(trial)
    with pytest.raises(ValueError):
        trial.snapshot(current, staged, wrong, "register", {}, ["code"])


@pytest.mark.parametrize("mutation", ["control", "opening", "window", "scope", "register",
                                       "hold", "version_scope", "official", "human"])
def test_mismatched_sources_or_authority_cannot_be_combined(trial, mutation):
    t = trial
    old, current, base, staged = reports(t)
    if mutation == "hold":
        old["holds"]["35"] = ["unrelated", "incomplete"]
        staged["control"] = t.key(old)
    elif mutation == "window":
        staged["requests"]["35"][0] = "another"
    elif mutation == "version_scope":
        current["scope"] = {"source":"other"}
    elif mutation == "official":
        staged["publication"] = True
    elif mutation == "human":
        current["academic_acceptance"] = True
    else:
        staged[mutation] = "wrong"
    current["plan"] = t.key(staged)
    with pytest.raises(ValueError):
        t.paired(old,current,base,staged)


def test_changed_passage_cannot_be_replaced_by_another_anchor(monkeypatch, trial):
    from catalog.services.research import chapter_arguments as ca
    monkeypatch.setattr(ca, "windows", lambda *args: iter([SimpleNamespace(key=lambda:"another")]))
    assert not trial.reopen(SimpleNamespace(view=None), [], {"ordinal":2}, {}, {}, ["w2"], {}, {}, lambda:None)
