from collections import defaultdict
from types import SimpleNamespace

import pytest
from catalog.services.research.reading_alternatives import families


def view(choices):
    app = SimpleNamespace(book=SimpleNamespace(source={"edition":"a"},snapshot="v"),
                          entries={},parents={},citations=defaultdict(list))
    for uid,uses in choices.items():
        item = dict(id=uid,edition="a",question="Q"+uid,statement="text",scope="",kind="test",
                    stance="unspecified",suggested_voice="unknown",publication_eligible=False,
                    retrieval_eligible=False)
        refs = []
        for pid,role in uses:
            app.parents[pid]="same sentence"
            app.citations[pid].append((uid,role))
            refs.append(dict(role=role,ref=dict(id=pid),parent=dict(id=app.parents[pid])))
        app.entries[uid]=dict(unit=item,selected=refs)
    return app


def test_visible_basis_excludes_context_and_stale_layout():
    from catalog.services.research.reading_alternatives import digest, usable
    report = dict(result=dict(units={"one":"a","two":"b","three":"c"}),source="reading")
    policy = dict(source="reading",knowledge=digest(report),version="version",index="index",
                  disputed=dict(units={"one":"a"}),counts=dict(contexts=2),holds=["three"],
                  publication=False,academic_review=None)
    status = dict(state="private_layout_trial",checkpoint=digest(policy),source="reading",knowledge=digest(report))
    assert usable(report,status,policy,"version","index")=={"one"}
    with pytest.raises(ValueError,match="stale_dispute"):
        usable(report,dict(status,source="next"),policy,"version","index")
    with pytest.raises(ValueError,match="stale_dispute"):
        usable(report,status,policy,"version","other")
    changed = dict(policy,disputed=dict(units={"three":"c"}))
    with pytest.raises(ValueError,match="stale_dispute"):
        usable(report,dict(status,checkpoint=digest(changed)),changed,"version","index")


def compare(choices):
    return list(families(view(choices),lambda:None))


def test_no_merging_by_sentence_partial_support_or_shared_background():
    examples = [("x","illustrates")]
    assert compare({"a":[("p","supports"),*examples],"b":[("q","supports"),*examples],
                    "c":[("p","supports"),("q","supports")]})==[]


def test_distinct_qualifications_and_speaker_are_visible_without_assuming_agreement():
    basis = [("p","supports"),("q","supports")]
    app = view({"z":[*basis,("r","qualifies")],"a":[*reversed(basis),("r","opposes")]})
    app.entries["z"]["unit"].update(scope="period",suggested_voice="actor")
    row, = families(app,lambda:None)
    assert row["members"]==["a","z"] and row["basis"]==["p","q"]
    assert row["variants"]==2 and row["missing_scope"]==1
    assert row["differing"]==["question","scope","suggested_voice"]
    assert row["meaning"]=="unverified" and not row["publication_eligible"] and not row["retrieval_eligible"]


def test_recompute_membership_on_withdrawal_and_new_revision():
    basis = [("p","supports")]
    two = {"a":basis,"b":basis}
    first, = compare(dict(two,c=basis))
    reduced, = compare(two)
    assert first["id"]==reduced["id"] and reduced["members"]==["a","b"]
    assert compare({"b":basis})==[]
    other = view(two)
    other.book.snapshot="next"
    later, = families(other,lambda:None)
    assert later["id"]!=first["id"]


@pytest.mark.parametrize("issue",["role","edition","missing","promoted","repeat"])
def test_reject_unbound_units(issue):
    app = view({"a":[("p","supports")]})
    if issue=="role":
        app.citations.clear()
    if issue=="edition":
        app.entries["a"]["unit"]["edition"]="other"
    if issue=="missing":
        app = view({"a":[("p","qualifies")]})
    if issue=="promoted":
        app.entries["a"]["unit"]["retrieval_eligible"]=True
    if issue=="repeat":
        app.entries["a"]["selected"]*=2
    with pytest.raises(ValueError):
        list(families(app,lambda:None))
