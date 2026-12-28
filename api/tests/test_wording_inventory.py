"""Coverage of the whole revision, not just sentences carrying a glossary entry or cue."""
import pytest

from catalog.services.research import wording_inventory as inventory
from .test_book_revisit import sample, terms, watch
from .test_book_wording import review


@pytest.mark.parametrize("reason,options", [
    ("no_other_page", dict(target="在当时的社会条件下。")),
    ("no_other_page", dict(also_input=True)),
    ("disputed", dict(hold=True)),
    ("listed_or_split", dict(index=terms(("共同责任划分", "known")))),
    ("listed_or_split", dict(index=terms(("共同责任划分仅限", "longer")))),
    ("no_row_signal", dict(target="共同责任划分由此产生。")),
    ("other_clause_or_overlap", dict(target="所谓分工，涉及共同责任划分。")),
    ("local_signal", dict()),
    ("local_signal", dict(target="共同责任划分很难，所谓责任划分仅限于本地。")),
])
def test_first_missing_stage_and_same_signal_locations(reason, options):
    view = review(**options)
    uid, = view.source.parents
    result = inventory.inventory(view, {uid}, watch)
    assert result["reasons"] == {uid: reason}
    assert result["counts"]["pages"] == 2
    assert (uid in result["examples"]) == (reason in inventory.STAGES[4:])
    assert result["signals"] == sorted([uid, node["target"], node["length"]]
                                        for _, node, *_ in inventory.bw.paths(view, {uid}, watch))


def test_page_missing_from_signal_guide_is_searched_and_never_becomes_evidence_of_meaning():
    view = review("共同责任划分由此产生。")
    assert not view.source.guide["pages"]
    uid, = view.source.parents
    result = inventory.inventory(view, [uid], watch)
    example = result["examples"][uid]
    assert example["length"] == 6 and example["right"] == view.book.evidence([(2, 0, 6)])["id"]
    assert example["stage"] == "no_row_signal" and not result["signals"]
    assert "共同责任划分" not in str(result)


def test_short_selections_and_fail_closed_on_changed_revision_or_incomplete_scan():
    view = sample()
    uid, = view.source.parents
    assert inventory.inventory(view, [uid], watch)["reasons"][uid] == "no_form"
    with pytest.raises(ValueError, match="unavailable_quote"):
        inventory.inventory(view, [uid, "unavailable"], watch)
    view.source.guide["counts"]["sentences"] += 1
    with pytest.raises(ValueError, match="incomplete_scan"):
        inventory.inventory(view, [uid], watch)
    view.source.guide["pages"][0][2] = "changed"
    with pytest.raises(ValueError, match="changed_page"):
        inventory.inventory(view, [uid], watch)


@pytest.mark.parametrize("options", [dict(role="opposes"), dict(flag=True)])
def test_context_only_and_invalid_source_never_start_a_probe(options):
    view = review(**options)
    with pytest.raises(ValueError, match="unavailable_quote"):
        inventory.inventory(view, view.source.parents, watch)
