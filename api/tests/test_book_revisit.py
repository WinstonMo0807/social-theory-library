"""A second page can change a reading even before it has its own working draft."""
from copy import deepcopy
from pathlib import Path

import pytest

from catalog.services.academic_reading import Page, Volume, digest
from catalog.services.research import book_revisit as revisits, book_review, reading_terms as rt
from .test_reading_terms import terms, edition, watch


def sample(target="所谓分層仅限于本地。", *, index=None, hold=False, role="supports",
           flag=False, hidden=False, also_input=False, origin="分层涉及多个群体。", quote="分层"):
    index = index or terms(("分层","strata"),("分層","strata"))
    original,packets,*_ = edition(index,"a",origin,quote,role,flag,hide=hidden)
    first, = original.book.pages
    book = Volume(dict(original.book.source,pages=2),
                  [first,Page(2,"second","ii",target,digest(target))],[])
    ref = book.evidence([(2,0,len(target))])
    if also_input:
        record = packets[0]
        record["context"].append(ref)
        record["coverage"].append(dict(id=ref["id"],state="语境"))
        record["id"] = digest({k:v for k,v in record.items() if k!="id"})
    elif hold:
        row = dict(source=dict(edition="a"),context=[ref],entries=[],
                   coverage=[dict(id=ref["id"],state="语境")])
        packets.append(dict(row,id=digest(row)))
    guide = rt.ctx.compile_guide(book,index,index.scan(book,watch),watch)
    view = book_review.EditionReview(book,packets,original.entries,watch)
    source = rt.Edition(view,packets,guide,index,set(),watch)
    return revisits.Revisit(source,packets,[ref["id"]] if hold else [],watch)


def test_distant_alias_and_qualification_have_verifiable_individual_dependencies():
    view = sample()
    row, = view.candidates("",watch)
    graph,node,left,right,line,cues = view.bind(*row)
    assert "definition" in cues and "condition" in cues
    assert view.book.verify(left)==["分层"] and view.book.verify(right)==["分層"]
    assert view.book.verify(cues["condition"])==["仅限于"]
    assert node["target"]==line["id"] and node["meaning"]=="unverified"
    assert not any(node[k] for k in ("speaker_verified","publication_eligible","retrieval_eligible"))
    for dep in [node["subject"],view.book.snapshot,"second",view.source.index.fingerprint,
                "ainput","afirst_reply",left["id"],right["id"],line["id"],cues["condition"]["id"]]:
        assert node["id"] in graph.affected([dep])
        assert view.bind(*row,withdrawn={dep}) is None
    card, = view.cards("本地",watch)
    path, = card["origins"][0]["paths"]
    assert "词表异名" in path["label"] and path["id"]==node["id"]
    assert {r["edition"] for r,_ in card["evidence"]+path["evidence"]}=={"a"}
    assert not list(view.cards("附会",watch))
    assert all(view.book.verify(r) for r,_ in card["evidence"]+path["evidence"])
    with pytest.raises(ValueError,match="different_scope"):
        rt.directions(view.source,view.source)


@pytest.mark.parametrize("options",[
    dict(hold=True),dict(also_input=True),dict(flag=True),dict(hidden=True),dict(role="qualifies"),
    dict(target="分層另有说法。所谓分类。"),dict(target="分層仍在；例外另述。"),
    dict(target="这里只是例外。"),dict(target="分層依旧。"),
    dict(index=terms(("分层","one"),("分层","two"),("分層","one"))),
    dict(index=terms(("分层","one"),("分層","two"))),
])
def test_no_implied_identity_context_reuse_or_borrowed_cue(options):
    assert not list(sample(**options).cards("",watch))


def test_revalidate_target_and_guard_against_missing_layout_or_replaced_terms():
    view = sample()
    group,seed,hit = next(view.candidates("",watch))
    with pytest.raises(ValueError,match="missing_layout_case"):
        revisits.Revisit(view.source,list(view.source.parents.values()),["unknown"],watch)
    bad = deepcopy(hit)
    bad.row[2].clear()
    with pytest.raises(ValueError,match="outside_revisit"):
        view.bind(group,seed,bad)
    with pytest.raises(ValueError,match="outside_revisit"):
        view.bind(group,seed,seed.hit)
    hit.row[2][0][2] += 1
    with pytest.raises(ValueError):
        view.bind(group,seed,hit)


def test_different_queries_do_not_rotate_identity_or_invent_new_sources():
    view = sample("分層仅限于本地。")
    candidates = [next(view.cards(q,watch)) for q in ("","分层","分層","本地")]
    assert len({row["id"] for row in candidates})==1
    assert all("论证相关" in row["text"] for row in candidates)


def test_second_clause_keeps_its_own_repeated_condition_and_withdrawal():
    text = "分类仅限于甲地，分層仅限于乙地。"
    view = sample(text)
    candidate, = view.candidates("",watch)
    _,node,_,_,_,cues = view.bind(*candidate)
    first,last = [view.book.evidence([(2,x,x+3)]) for x in
                  (text.index("仅限于"),text.rindex("仅限于"))]
    assert cues == {"condition":last}
    assert view.bind(*candidate,withdrawn=[first["id"]])[1]==node
    assert view.bind(*candidate,withdrawn=[last["id"]]) is None
    assert not list(sample("分类仅限于甲地，分層另有说法。").cards("",watch))


def test_sort_by_local_roles_not_a_definition_in_another_clause():
    view = sample("所谓类别，分層仅限于本地。所谓分層。")
    first,second = view.candidates("",watch)
    assert list(view.bind(*first)[-1])==["definition"]
    assert list(view.bind(*second)[-1])==["condition"]


def test_an_unrelated_posting_across_a_hard_cut_cannot_hide_a_complete_word():
    index = terms(("分层","strata"),("分層","strata"),("边界","border"))
    row = "所谓分層".ljust(339,"甲")+"边"
    view = sample(row+"界仅限于别处。",index=index)
    candidate, = view.candidates("",watch)
    _,_,_,_,line,cues = view.bind(*candidate)
    assert view.book.verify(line)==[row] and list(cues)==["definition"]
    assert not list(view.cards("别处",watch))
    split_word = "所谓".ljust(339,"甲")+"分層。"
    assert not list(sample(split_word,index=index).cards("",watch))


def test_audit_distinguishes_skipped_paths_from_an_extra_cue(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for path in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/path))
    from books import check_revisits
    index = terms(("分层","strata"),("分層","strata"),("边界","border"))
    target = "分类仅限于甲地，分層仅限于乙地。分类仅限于甲地，所谓分層仅限于乙地。"
    target += "所谓分層".ljust(339,"甲")+"边界。"
    view = sample(target,index=index)
    result = check_revisits.inspect(view.source,list(view.source.parents.values()),set(),watch)
    counts = result["counts"]
    assert counts["cards"]==3 and counts["cue_condition"]==2
    assert counts["previously_skipped_later_clause"]==1
    assert counts["previously_skipped_at_cut"]==1
    assert counts["existing_path_with_extra_cue"]==1


def test_one_position_keeps_different_readings_and_all_late_arrivals():
    source = sample("所谓分層涉及分層。所谓分層。所谓分層。").source
    entry = deepcopy(next(iter(source.view.entries.values())))
    original_id = entry["unit"].pop("id")
    entry["unit"].update(scope="另一范围",statement="相反解释")
    uid = entry["unit"]["id"] = digest(entry["unit"])
    record = deepcopy(source.parents[original_id])
    record["entries"].append(entry)
    record.pop("id")
    record["id"] = digest(record)
    def cards(visible,**options):
        view = book_review.EditionReview(source.book,[record],visible,watch)
        volume = rt.Edition(view,[record],source.guide,source.index,set(),watch)
        return list(revisits.Revisit(volume,[record],[],watch).cards("",watch,**options))
    both = {original_id,uid}
    rows = cards(both)
    assert len({row["id"] for row in rows})==3
    assert rows==cards(both,take=1)+cards(both,skip=1,take=2)
    assert cards(both,skip=3,take=1)==[]
    assert all(len(row["origins"])==2 and len(row["evidence"])==1 for row in rows)
    assert rows[0]["origins"][1]["scope"]=="另一范围"
    assert len({p["id"] for row in rows for o in row["origins"] for p in o["paths"]})==8
    restricted = cards({uid})
    assert all([o["id"] for o in row["origins"]]==[uid] for row in restricted)
    assert [row["id"] for row in restricted]==[row["id"] for row in rows]
    assert not cards(set())


def test_incremental_reuse_checks_draft_scope_and_edition_identity(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for path in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/path))
    from books.check_revisits import equivalent

    current = {"books":{"a":"part","b":"new_b"}}
    old = {"books":{"a":"part","b":"old_b"}}
    part = {"edition":"a","entry":{"snapshot":"edition_v1"},"summary":{"counts":{"drafts":2}}}
    register = dict(edition="a",part="part",snapshot="edition_v1",
                    rows=[[None]*7+[[["u"],["v"],["v"]]]])
    def policy(units,blocked=None):
        return {"by_edition":{"a":blocked or []},"contexts":{},"disputed":{"units":units}}
    prev = policy({"u":1,"b1":2})
    def reuse(new, *, previous=old, snapshot="edition_v1"):
        return equivalent("a",previous,current,prev,new,register,part,snapshot)
    assert reuse(policy({"u":1,"b2":3}))
    register["rows"][0][3] = "input_only"
    assert not reuse(dict(prev,contexts={"input_only":{}}))
    assert reuse(dict(prev,contexts={"different_book":{}}))
    assert not reuse(policy({"v":1,"b1":2}))
    assert not reuse(policy({"u":2}))
    assert not reuse(policy({"u":1},["blocked"]))
    assert not reuse(prev,previous={"books":{"a":"replaced"}})
    with pytest.raises(ValueError):
        reuse(prev,snapshot="new_revision")
    register["rows"][0][7] = [["u"]]
    with pytest.raises(ValueError):
        reuse(prev)


def test_later_sentence_can_be_withdrawn_by_its_own_boundaries(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for path in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/path))
    from books.revisit_delta import lineage

    original = sample()
    source = original.source
    # 2:4 is the already-bound term. Use a genuinely independent sentence boundary.
    clause = source.book.evidence([(2,2,8)])
    row = dict(context=[clause],coverage=[dict(id=clause["id"],state="语境")])
    records = [*source.parents.values(),row]
    review = revisits.Revisit(source,records,[],watch)
    candidate, = review.candidates("",watch)
    before,after = original.bind(*candidate),review.bind(*candidate)
    assert clause["id"] not in before[1]["refs"] and clause["id"]!=after[4]["id"]
    allowed = {clause["id"]}
    assert lineage(before,after,allowed)==[clause["id"]]
    with pytest.raises(ValueError):
        lineage(before,after,set())
    for change in (dict(target="changed"),dict(subject="other"),dict(refs=[clause["id"]]),
                   dict(refs=before[1]["refs"]),dict(refs=after[1]["refs"]+[clause["id"]])):
        with pytest.raises(ValueError):
            lineage(before,(after[0],dict(after[1],**change),*after[2:]),allowed)
    with pytest.raises(ValueError):
        lineage(before,(*after[:4],clause,after[5]),allowed)
    assert review.bind(*candidate,withdrawn=[clause["id"]]) is None
    held = revisits.Revisit(source,records,[clause["id"]],watch)
    assert not list(held.cards("",watch))
