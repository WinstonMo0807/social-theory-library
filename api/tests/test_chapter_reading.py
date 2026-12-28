import pytest

from catalog.services.academic_reading import Volume, digest
from catalog.services.retrieval import chapter_ledger, chapter_gap
from catalog.services.retrieval import chapter_map as cm, chapter_reading as cr, chapter_graph as cg
from .test_academic_reading import volume, guard


def data(*, status="mapped", duplicate=False, wrong=False):
    texts = ["扉页", "第 一章 学术。作者说请参看第 二 章。", "", "第二章 出处。限制。"]
    heads = [dict(id="a", page=2, start=0, kind="chapter", order=1, title="第一章 学术"),
             dict(id="b", page=4, start=0, kind="chapter", order=2, title="第二章 出处" if not wrong else "第二章 误")]
    if duplicate:
        heads.append(dict(heads[1], id="c", order=3))
    src = volume(*texts)
    book = Volume(dict(src.source, structure_status=status), src.pages, heads)
    plan = book.plan(guard)
    rows = []
    for i, part in enumerate(plan["parts"]):
        body, proofs = cr.dr.prepare(book, plan, i)
        blocks = list(cr.dr.portions(body))
        rows.append([part["proof"], digest(blocks), len(proofs), len(blocks)])
    return book, plan, dict(snapshot=book.snapshot, assignments=rows)


def answer(args, i=1):
    key, body, schema, proofs = cr.request(*args, i, "model")
    unit = dict(类型="论证依据", 问题="指何处？", 释义="参看别章", 声音="未明", 人名="",
                立场="未明", 术语="", 界限="", 依据=[dict(句=2, 作用="支持")])
    raw = dict(逐句={str(n):"语境" if n==1 else "引述" for n in proofs}, 提案=[unit], 补读="")
    return dict(input=key, request=digest(["model",cr.PROMPT,body,schema,cr.LIMIT]), reply=raw, model="model")


@pytest.mark.parametrize("opts,reason", [({}, "possible_destination"), (dict(status="needs_structure_review"),
                          "unverified"), (dict(duplicate=True),"ambiguous"), (dict(wrong=True),"unverified")])
def test_pointers_are_literal_candidates(opts, reason):
    args = data(**opts)
    atlas = cm.intervals(*args, guard)
    assert atlas["runs"][0]["flags"][0] == "unassigned"
    assert atlas["runs"][1]["gaps"] == [3]
    assert atlas["unplaced"] == (["b"] if opts.get("duplicate") else [])
    link, = cm.pointers(args[0], atlas, guard)
    assert link["reason"] == reason
    assert args[0].verify(link["source"]) == ["第 二 章"]
    if opts:
        assert link["target"] is None
    else:
        assert args[0].verify(link["target"]) == ["第二章 出处"]
    assert link["state"] == "machine_candidate"


def test_binding_and_replay_distinguish_context_from_evidence():
    args = data()
    raw = answer(args)
    result = cr.bind(*args, 1, "model", raw)
    assert result["status"] == "有成果" and result["approval"] == "unreviewed"
    item, = result["units"]
    assert item["state"] == "machine_candidate" and "machine_interpretation" in item["review_flags"]
    assert item["evidence"][0]["ref"] == result["labels"][1]["ref"]
    assert cr.bind(*args, 1, "model", raw) == result
    for field in ("model", "input", "request"):
        with pytest.raises(ValueError):
            cr.bind(*args, 1, "model", dict(raw, **{field:"unknown"}))
    with pytest.raises(ValueError):
        cr.bind(*args, 2, "model", raw)
    del raw["reply"]["逐句"]["2"]
    with pytest.raises(ValueError):
        cr.bind(*args, 1, "model", raw)


def packet(req, result):
    handle, prompt, body, shape, limit = req
    return dict(model="model", input=handle, request=digest(["model",prompt,body,shape,limit]), reply=result)


def notebook_fixture():
    args = data()
    book, plan, row = args
    atlas = cm.intervals(*args,guard)
    atlas["pointers"] = list(cm.pointers(book,atlas,guard))
    left, right = atlas["runs"][1:]
    sheets = [answer(args)]
    for rev in (False, True):
        req = cg.rv.labels(*args,1,"model",rev)
        sheets.append(packet(req, {"1":"语境","2":"材料" if rev else "引述"}))
    raw = dict(问题="可去哪一章核实？",释义="建议看后文",类别="研究问题",声音="未明",极性="未明",
               适用范围="",依据=["2"],限定=[],异议=[],待查="")
    a = packet(cg.notes.request(*args,1,"model"), raw)
    sheets.append(a)
    proposal = cg.clause_review.request(*args,1,"model",a)
    sheets.append(packet(proposal, dict(依据="2",限定="无",异议="无",覆盖="有直接依据",疑点="再核")))
    return args,atlas,left,right,{s["input"]:s for s in sheets}


def test_reverse_dependencies_and_distinct_qualifiers():
    args,atlas,left,right,sheets = notebook_fixture()
    book,plan,row = args
    labels,drafts = cg.reread(*args,left,"model",sheets.__getitem__,guard)
    checks = cg.assessments(*args,"model",labels,drafts,sheets.__getitem__,guard)
    graph, proofs = cg.build(book,plan,atlas,left,right,labels,drafts,reviews=checks)
    assert labels[1][1]["conflict"] and not checks[1]["publication_eligible"]
    assert not graph.collection(kind="reading_lead")
    wiki, = graph.collection(kind="wiki_block")
    pointer, = graph.collection(kind="chapter_pointer")
    unquoted = labels[1][0]["ref"]["id"]
    assert unquoted not in wiki["refs"]
    assert wiki["id"] in graph.affected([unquoted])
    assert pointer["id"] not in graph.affected([unquoted])
    assert pointer["id"] in graph.affected([right["title"]["id"]])
    assert wiki["id"] in graph.affected([pointer["refs"][0]])
    reviews = checks[1]["selected"]
    reviews[0]["ref"] = right["title"]
    with pytest.raises(ValueError):
        cg.build(book,plan,atlas,left,right,labels,drafts,reviews=checks)


def test_distinct_raw_clauses_can_have_separate_roles_in_one_sentence():
    args,atlas,left,right,sheets = notebook_fixture()
    book = volume("条件甲，结论乙。")
    ref = book.evidence([(1,0,len(book.pages[0].text))])
    rows, parts = cg.clause_review.clauses(book,{1:ref})
    assert [r[2] for r in rows] == ["条件甲，","结论乙。"]
    assert parts["1"][0] == parts["2"][0] == 1
    assert [book.verify(p)[0] for n,p in parts.values()] == [r[2] for r in rows]
    labels,drafts = cg.reread(*args,left,"model",sheets.__getitem__,guard)
    last = list(sheets.values())[-1]
    last["reply"]["限定"]="2"
    check = cg.assessments(*args,"model",labels,drafts,sheets.__getitem__,guard)[1]
    assert check["status"]=="hold" and "selected" not in check
    last["reply"]["限定"]="5"
    with pytest.raises(ValueError):
        cg.assessments(*args,"model",labels,drafts,sheets.__getitem__,guard)


def test_replay_does_not_mix_a_changed_source_or_reversed_trial():
    args,atlas,left,right,sheets = notebook_fixture()
    a,b = list(sheets)[1:3]
    sheets[a],sheets[b] = sheets[b],sheets[a]
    with pytest.raises(ValueError):
        cg.reread(*args,left,"model",sheets.__getitem__,guard)
    sheets[a],sheets[b] = sheets[b],sheets[a]
    sheets[b]["reply"].pop("1")
    with pytest.raises(ValueError):
        cg.reread(*args,left,"model",sheets.__getitem__,guard)


@pytest.mark.parametrize("overlap",[False, True])
def test_chapter_does_not_double_count_or_promote(overlap):
    args,atlas,left,right,sheets = notebook_fixture()
    labels,drafts = cg.reread(*args,left,"model",sheets.__getitem__,guard)
    book,plan,row = args
    leaves = dict(plan=digest(plan),snapshot=book.snapshot,by_order=[[1,[1]],[2,[1,2]]])
    old = dict(index=1, proof=plan["parts"][1]["proof"], size=2, covered=2, holds=["test"])
    legacy = dict(plan=digest(plan), snapshot=book.snapshot, windows=[old] if overlap else [],
                  counts=dict(visited=int(overlap), blocked=int(overlap), eligible=0, partial=0))
    params = [plan,row["assignments"],leaves,legacy,labels,drafts,guard]
    out = chapter_ledger.combine(*params)
    assert out["counts"]["overlap"]==int(overlap) and out["counts"]["unread"]==2
    assert out["counts"]["visited"]==out["counts"]["blocked"]==1
    assert out["counts"]["touched"]==2 and out["counts"]["eligible"]==0
    assert out["leaves"]=={"待补读":1,"尚未处理":1}
    legacy["counts"]["partial"]=1
    with pytest.raises(ValueError):
        chapter_ledger.combine(*params)


def test_gap_signal_does_not_treat_a_dark_margin_as_text():
    pixels = bytearray([255]*100)
    pixels[1] = 0
    result = chapter_gap.coverage(bytes(pixels),10,10)
    assert result["dark"]==1 and result["inside"]==0
    pixels[26] = 40
    result = chapter_gap.coverage(bytes(pixels),10,10)
    assert result["dark"]==2 and result["inside"]==1
    with pytest.raises(ValueError):
        chapter_gap.coverage(bytes(pixels),1,10)


def test_file_fingerprint_must_match_the_authorized_asset(tmp_path):
    file = tmp_path/"sample.pdf"
    file.write_bytes(b"sample")
    path, stamp = chapter_gap.fingerprint(file,tmp_path,digest("sample"),guard)
    assert path==file.resolve() and stamp==chapter_gap.signature(file)
    file.write_bytes(b"changed")
    with pytest.raises(ValueError):
        chapter_gap.fingerprint(file,tmp_path,digest("sample"),guard)
    (tmp_path/"other").mkdir()
    with pytest.raises(ValueError):
        chapter_gap.fingerprint(file,tmp_path/"other",digest("changed"),guard)


@pytest.mark.parametrize("change", [dict(人名="虚构"), dict(术语="虚构"), dict(依据=[dict(句=3,作用="支持")]),
                                    dict(依据=[dict(句=True,作用="支持")]), dict(依据=[dict(句=1,作用="背景")])])
def test_invalid_proposal_preserves_other_readings(change):
    args = data()
    raw = answer(args)
    entries = raw["reply"]["提案"]
    entries.append(dict(entries[0], **change))
    result = cr.bind(*args, 1, "model", raw)
    assert result["status"] == "待补读" and len(result["units"]) == len(result["rejected"]) == 1
    assert "虚构" not in str(result)


def test_original_text_required_and_missing_not_completed():
    args = data()
    raw = answer(args)
    raw["reply"]["提案"] = []
    result = cr.bind(*args, 1, "model", raw)
    assert result["unbound"] == [2] and result["status"] == "待补读"
    args[-1]["assignments"][1][0] = "changed"
    with pytest.raises(ValueError):
        cm.intervals(*args, guard)
    with pytest.raises(ValueError):
        cr.bind(*args, 1, "model", raw)
