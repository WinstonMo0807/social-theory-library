from copy import deepcopy

import pytest

from catalog.services.retrieval.circulation import project
from .test_wiki_passages import materials, uid


def inventory():
    blocks = materials()
    blocks["2"]["evidence"].update(work="w2", edition="e2", asset=uid(8), revision=uid(9))
    current, books, hashes = [], {}, {}
    for row in blocks.values():
        e = row["evidence"]
        ed = e["edition"]
        src = dict(work=e["work"], edition=ed, asset=e["asset"], rev=e["revision"],
                   scope=ed+"scope", revision=ed+"published", access="public")
        hashes[e["asset"]] = ed+"file"
        info = dict(source=src,generation="gen",document="doc"+ed,publication="pub"+ed,
                    structure="struct"+ed,text_hash="text"+ed)
        books[ed] = dict(info=info, access="public", file_hash=hashes[e["asset"]],kb=uid(12),complete=True)
        current.append(deepcopy(src))
    return books, current, hashes, "gen", blocks


@pytest.mark.parametrize("field", ["edition","work","asset","revision","scope","access","rev","file",
                                   "missing","incomplete","generation"])
def test_rebuild_rechecks_the_source_and_keeps_other_work(field):
    args = inventory()
    books, current, hashes, _, blocks = args
    baseline = project(*args)
    pair = ["1","2"]
    original = baseline.comparison(blocks,pair)
    assert len(original["dependencies"]) == len(baseline.documents) == 2
    if field == "missing":
        current.pop(0)
    elif field == "file":
        hashes[uid(3)] = "replacement"
    elif field == "generation":
        books["e"]["info"]["generation"] = "prior"
    elif field == "incomplete":
        books["e"]["complete"] = False
    else:
        current[0][field] = "updated"
    later = project(*args)
    assert len(later.documents) == 1
    held = later.comparison(blocks,pair)
    assert held["dependencies"] == original["dependencies"][1:]
    assert uid(1) not in held["content"] and uid(2) in held["content"]
    assert not held["retrieval_eligible"] and not held["publication_eligible"]
    assert project(*inventory()) == baseline


@pytest.mark.parametrize("reason", ["e","w",uid(3),uid(4),"efile","pube","structe","texte","doce"])
def test_retired_edition_changes_search_and_wiki_together(reason):
    args = inventory()
    held = project(*args,withdrawn=[reason])
    assert len(held.documents) == 1 and held.suppressed == {"1"}
    packet = held.payload("0"*64,123)
    assert packet["Active"] == list(held.documents)
    assert list(packet) == ["Shelf","Epoch","Expires","Active"]
    assert packet["Expires"] == 90_000_000_123


def test_editorial_withdrawal_preserves_base_recall_and_does_not_leak_into_other_block():
    args = inventory()
    old = project(*args)
    edited = project(*args,withdrawn=["cue1"])
    assert edited.documents == old.documents and edited.suppressed == {"1"}
    empty = project(*args,withdrawn=["obj"])
    assert not empty.comparison(args[-1],["1","2"])["dependencies"]
    args[-1]["1"]["form"] = "替换"
    with pytest.raises(ValueError):
        edited.comparison(args[-1],["1","2"])


def test_registered_source_cannot_enter_public_cue_sheet():
    books, current, hashes, gen, blocks = inventory()
    books["e"]["access"] = books["e"]["info"]["source"]["access"] = current[0]["access"] = "registered"
    state = project(books,current,hashes,gen,blocks)
    assert len(state.documents) == 2 and state.suppressed == {"1"}
    with pytest.raises(ValueError):
        project(books,current+current,hashes,gen,blocks)
    blocks["2"]["evidence"]["work"] = "w"
    with pytest.raises(ValueError):
        project(books,current,hashes,gen,blocks)
