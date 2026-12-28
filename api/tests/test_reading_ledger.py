from copy import deepcopy
import json
from pathlib import Path

import pytest

from catalog.services.academic_units import VERSION
from catalog.services.retrieval import reading_ledger as ledger, voice_probe as vp
from .test_academic_reading import digest, guard
from .test_dense_readings import pair_fixture, sample


def replay(plan, lengths, whole=None, split=None, discourse=None, notes=None):
    leaves = dict(snapshot=plan["snapshot"], plan=digest(plan),
                  by_order=[[1, [0]], [2, list(range(len(lengths)))]])
    slots = [[part["proof"], "k", size, 1] for part, size in zip(plan["parts"], lengths, strict=True)]
    return ledger.reconcile(plan, leaves, slots, "m", whole or {}, split or {},
                            discourse or {}, notes or [], guard)


def result(plan, state="待补读"):
    return dict(proof=plan["parts"][0]["proof"], approval="unreviewed", input="k",
                protocol=VERSION, status=state, model="m", units=[])


def test_sentence_note_is_not_a_second_read_and_does_not_leak():
    dn, args, answer = pair_fixture()
    book, plan, pair, rows, _ = args
    lengths = [len(vp.dr.prepare(book, plan, i)[1]) for i in pair]
    note = dn.bind(*args, answer)
    r = replay(plan, lengths, {0:result(plan)}, discourse=dict(enumerate(rows)), notes=[(pair, note)])
    assert r["counts"]["drafts"] == 1
    assert r["counts"]["visited"] == r["counts"]["blocked"] == 2
    assert r["counts"]["touched"] == sum(lengths)
    assert "machine_question" in r["note_flags"] and "machine_question" not in r["sentence_flags"]
    assert "machine_question" not in r["flags"]
    assert r["counts"]["complete"] == r["counts"]["eligible"] == 0
    assert r["leaf_states"] == {"待补读":2}
    assert note["unit"]["statement"] not in str(r)
    assert book.pages[0].text not in str(r)
    for field, value in (("retrieval_eligible",True), ("approval","published"),
                         ("source_parts", []), ("reading_ids", [])):
        altered = deepcopy(note)
        altered["unit"][field] = value
        with pytest.raises(ValueError):
            replay(plan, lengths, discourse=dict(enumerate(rows)), notes=[(pair, altered)])
    with pytest.raises(ValueError):
        replay(plan, lengths, discourse={0:rows[0]}, notes=[(pair, note)])


def test_missing_last_window_keeps_overlapping_paragraph_open():
    _, (book, plan, pair, rows, _), _ = pair_fixture()
    lengths = [len(vp.dr.prepare(book, plan, i)[1]) for i in pair]
    r = replay(plan, lengths, discourse={0:rows[0]})
    assert r["counts"]["unread"] == r["counts"]["visited"] == 1
    assert r["leaf_states"] == {"待补读":1, "尚未处理":1}


@pytest.mark.parametrize("bad", ["model","snapshot","part","status","records","proofs"])
def test_do_not_reattach_drifted_sentence_data(bad):
    _, plan, _, _, row = sample("原句。")
    row[bad] = [] if bad in ("records", "proofs") else "changed"
    with pytest.raises(ValueError):
        replay(plan, [1], discourse={0:row})


def recovery(plan):
    return dict(proof=plan["parts"][0]["proof"], index=0, model="m", total=2,
                covered=1, pending=1, parts=2, plan=digest(plan),
                children=[dict(ids=[1], key="k", reading=result(plan))])


def test_split_must_cover_once_and_never_replace_whole():
    _, plan, _, _, _ = sample("甲。乙。")
    r = recovery(plan)
    a = replay(plan, [2], split={0:r})
    assert a["counts"]["partial"] == 1 and a["counts"]["visited"] == 0
    assert a["leaf_states"] == {"尚未处理":2}
    r.update(pending=0, covered=2)
    r["children"].append(dict(ids=[2], key="other", reading=dict(result(plan),input="other")))
    b = replay(plan, [2], split={0:r})
    assert b["counts"]["partial"] == 0 and b["counts"]["visited"] == 1
    assert b["counts"]["eligible"] == 0 and b["counts"]["blocked"] == 1
    with pytest.raises(ValueError, match="two_parent_states"):
        replay(plan, [2], whole={0:result(plan)}, split={0:r})
    for bad in (True, 1, 3):
        r["children"][1]["ids"] = [bad]
        with pytest.raises(ValueError, match="split_coverage"):
            replay(plan, [2], split={0:r})


@pytest.mark.parametrize("state", ["待补读","原文异常","仅语境","无成果","有成果"])
def test_parent_coverage_is_not_approval(state):
    _, plan, _, _, _ = sample("甲。")
    row = result(plan, state)
    if state in ("有成果","待补读"):
        row["units"] = [dict(id=str(i), voice=v, review_flags=f, state="machine_candidate")
                        for i,(v,f) in enumerate([("未明",[]),("作者",["open"]),("作者",[])])]
    a = replay(plan, [1], whole={0:row})
    assert a["counts"]["eligible"] == (state == "有成果")
    assert a["counts"]["complete"] == (state not in ledger.HELD)
    assert a["human_review"] is None


@pytest.mark.parametrize("mode", ["structured", "compact", "json"])
@pytest.mark.parametrize("invert", [True, False])
def test_codes_are_reversible_but_missing_or_extra_labels_are_not_allowed(mode, invert):
    body = dict(before="", after="", focus=[[3,2,"原句。"]])
    _, request, schema = vp.render(body, mode, invert)
    codes = request["选项"]
    raw = {"3":{"声音":"A","极性":"B"}}
    if mode == "structured":
        raw["3"].update(功能=["经验材料"], 承接="无", 理由="")
    assert (schema == "json") == (mode == "json")
    assert vp.decode(body, mode, invert, raw) == {"3":[codes["声音"]["A"],codes["极性"]["B"]]}
    for bad in ({}, {"3":{}}, {"3":dict(raw["3"],声音="甲")}, {"4":raw["3"]},
                {"3":dict(raw["3"],quoted="正文")}):
        with pytest.raises(ValueError):
            vp.decode(body, mode, invert, bad)


def test_operations_merges_only_known_writers_and_only_returns_counts(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import compilation_status as panel
    root = tmp_path/"stats"
    root.mkdir(mode=0o700)
    for name in ("discourse-1","titles-1","unrelated"):
        (root/name).mkdir(mode=0o700)
    for folder, times in ((root,range(101)),(root/"discourse-1",[200]),(root/"unrelated",[250])):
        path = folder/"model.jsonl"
        with path.open("x") as f:
            path.chmod(0o600)
            for t in times:
                print(json.dumps(dict(at=t, complete=True, prompt=t, generated=1, text="私人材料")),file=f)
    (root/"titles-1/model.jsonl").hardlink_to(root/"model.jsonl")
    assert panel.usage(root) == dict(records=100, incomplete=0, unknown=0, tokens=sum(range(2,101))+300)
    panel.record(root,"coverage","snapshot",dict(visited=2, unread=3, eligible=0, private="不可显示"))
    assert panel.status(root)["reports"]["coverage"]["counts"] == dict(visited=2, unread=3, eligible=0)
    (root/"paired-source-1").symlink_to(root/"unrelated")
    with pytest.raises(ValueError):
        panel.usage(root)


def test_explicit_chinese_labels_remain_the_same_when_options_move():
    from catalog.services.retrieval import voice_terms as words
    body = dict(before="开头",after="后文",focus=[[11,3,"原句。"],[12,3,"续句。"]])
    response = {"12":{"声音":"未明","极性":"肯定"},"11":{"声音":"作者","极性":"否定"}}
    answers = []
    for invert in (False,True):
        prompt,req,schema = words.render(body,invert)
        assert "字母" not in prompt and req["原句"] == {"11":"原句。","12":"续句。"}
        assert req["选项"]["极性"] == list(vp.dr.POLARITY[::-1] if invert else vp.dr.POLARITY)
        assert schema["properties"]["11"]["properties"]["极性"]["enum"] == req["选项"]["极性"]
        answers.append(words.decode(body,invert,response))
        with pytest.raises(ValueError):
            words.decode(body,invert,{"11":{"声音":"作者","极性":"D"},"12":response["12"]})
    assert words.differences(*answers)==dict(n=2,voice=2,polarity=2,joint=2,known=1,
                                             unknown_left=1,unknown_right=1)
    with pytest.raises(ValueError):
        words.differences(answers[0],[])
