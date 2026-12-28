from copy import deepcopy

import pytest

from catalog.services.research import repeat_review
from .test_ordered_compilation import setup, oc, answer


def sample(mode):
    book, rows, packet, item = setup()
    changed = dict(item, 依据=["2","2","2"])
    if mode == "other":
        changed["限定"] = ["2"]
    if mode == "empty":
        changed.update(依据=[], 举例=["3","3"])
    items = [changed, item] if mode == "duplicate" else [changed]
    reply = answer(oc.request(book,rows,0,len(rows),"m"),dict(判断=items,待查=""))
    record = oc.bind(book,rows,packet,0,len(rows),"m",reply)
    return book, record, packet, rows, "m", reply


def test_repeated_code_is_review_only_and_cross_page_anchor_is_preserved():
    args = sample("same")
    old = deepcopy(args[1])
    raw = deepcopy(args[-1])
    result = repeat_review.review(*args, 0)
    assert args[1] == old and not args[1]["entries"] and args[-1] == raw
    assert result["original"] != result["proposed"]
    assert result["edits"] == [["依据",1,"2"],["依据",2,"2"]]
    assert [v[0] for v in result["evidence"]] == ["supports","qualifies","illustrates"]
    assert result["evidence"][2][1] == args[3][1].proof["id"]
    assert len(args[3][1].proof["segments"]) == 2
    assert result["status"] == "held_for_review" and not result["retrieval_eligible"]
    assert not result["publication_eligible"]
    assert repeat_review.review(*args, 0) == result
    with pytest.raises(ValueError,match="wrong_hold"):
        repeat_review.review(*args, False)
    args[1]["id"] = "other"
    with pytest.raises(ValueError, match="stale_record"):
        repeat_review.review(*args,0)


@pytest.mark.parametrize("mode,error", [
    ("other","multiple_roles"), ("empty","missing_basis"), ("duplicate","duplicate_proposal")])
def test_no_remedy_for_different_meanings_or_invalid_items(mode,error):
    with pytest.raises(ValueError,match=error):
        repeat_review.review(*sample(mode),0)
