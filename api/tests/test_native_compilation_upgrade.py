from copy import deepcopy
from dataclasses import replace

import pytest
from rest_framework.exceptions import ValidationError

from catalog.services import intelligence as runner
from catalog.services.intelligence_chapters import observed_boundaries
from catalog.services.intelligence_provider import prepare_call
from catalog.services.intelligence_social import batch_packet
from tests.test_candidate_exact_compilation_budget import config, data
from tests.test_knowledge_core import source


def test_native_compact_claim_reconstitutes_attribution_conditions_and_exact_offsets(settings):
    settings.MAC_INTELLIGENCE_ENABLED = True
    native = replace(config(), reasoning={"compact_json":True, "evidence_mode":"source_span_ids_v2"})
    quote = "甲认为，条件乙成立时结论才成立。"
    ranges = [{"kind":"paragraph", "page_number":7, "text":quote, "start":9, "end":9+len(quote)}]
    _, _, schema, resolve, _ = prepare_call(native, 2, runner.ANALYSIS_PROMPT,
                                            data("第三章", ranges), runner.ANALYSIS_SCHEMA)
    entity = {"ref":"e1", "name":"甲", "type":"person", "def":"", "ctx":"被引述者"}
    claim = {"t":"结论仅在乙成立时适用", "p":"限定", "x":"direct_quote", "who":"e1", "sub":"", "obj":"",
             "cond":{"other":"条件乙成立时"}, "ev":[{"ids":["s1"], "stance":"qualifies"}]}
    wire = {"sum":"归属与条件", "q":[], "ent":[entity], "claims":[claim]}
    assert not schema["properties"]["claims"]["items"]["properties"]["cond"]["additionalProperties"]
    canonical = resolve(wire)
    runner.validate_analysis(canonical, ranges)
    a = canonical["assertions"][0]
    assert (a["claimant"], a["conditions"], a["evidence"][0]["exact"], a["evidence"][0]["start"]) == (
        "甲", claim["cond"], quote, 9)
    unknown = deepcopy(wire)
    unknown["claims"][0]["cond"] = {"unknown_scope":"条件乙"}
    with pytest.raises(ValidationError):
        resolve(unknown)


def test_chapter_offsets_exclude_contents_and_running_headers():
    pages = [(1, "目录\n第一章 权威与制度\n第二章 社会关系"),
             (2, "第一章\n\n权威与\n制度\n\n论述。"),
             (3, "第一章权威与制度3\n\n论述。"),
             (4, "2\n\n第二章\n社会关系\n\n论述。")]
    headings = observed_boundaries(pages)
    assert list(headings) == [(2,0),(4,3)]
    assert all(dict(pages)[p][o:h["end"]] == h["title"] for (p,o),h in headings.items())
    assert headings[2,0]["title"] == "第一章\n\n权威与\n制度"


def test_shared_evidence_preserves_claim_specific_stance_and_local_ids():
    from types import SimpleNamespace
    from catalog.services.intelligence_social import batch_reading_schema, claim_packet, schema

    original = {"stance":"supports", "segments":[{"page_number":1,"start":2,"end":3,"exact":"甲"}]}
    fields = {"predicate":"限定","category":"proposition","expression":"criticized_claim",
              "direction":"directed","conditions":{"other":"仅乙"}}
    artifact = SimpleNamespace(pk="analysis", output_hash="hash", input_manifest={"ranges":[]})
    run = SimpleNamespace(document_revision_id="rev")
    packets = [claim_packet(run, {**fields,"text":"命题","evidence":evidence}, artifact, [("quoted","甲")])
               for evidence in ([original], [{**original,"stance":"opposes"},original])]
    assert all(p["claim_fields"] == fields for p in packets)
    batch = batch_packet(packets)
    assert len(batch["sources"]) == 2
    for i, claim in enumerate(batch["claims"]):
        assert {k:batch["sources"][v] for k,v in claim["evidence"].items()} == packets[i]["evidence"]
        assert claim["source_mentions_pending_identity_review"] == packets[i]["source_mentions_pending_identity_review"]
        assert claim["claim_fields"] == packets[i]["claim_fields"]

    single = schema(packets[0]["evidence"], entity_ids=[], revision_id="rev")["properties"]
    assert single["source_revision_id"] == {"const": "rev"}
    assert single["context_evidence"]["items"]["enum"] == ["e0"]
    assert single["attributions"]["items"]["properties"]["speaker_id"]["enum"] == [None]
    reading = batch_reading_schema(batch["claims"], {"source_revision_id"})
    fields = reading["properties"]["results"]["items"]["properties"]["reading"]["properties"]
    assert "source_revision_id" not in fields
    for field in (fields["context_evidence"], *(branch["properties"]["evidence"] for branch in fields["qualifiers"]["items"]["anyOf"]),
                  fields["usages"]["items"]["properties"]["sense_candidates"]["items"]["properties"]["opposing_evidence"]):
        assert field["items"]["enum"] == ["e0", "e1"]


def test_unresolved_readings_are_reviewed_before_proposing_wiki_or_graph_claims():
    from catalog.services.intelligence_social import unresolved_reading
    reading = {"processing_status": "complete", "semantic_status": "supported",
               "attributions": [{"id": "a", "semantic_status": "supported"}]}
    assert unresolved_reading({"social_context": reading}) is None
    disputed = {**reading, "qualifiers": [{"id": "q", "semantic_status": "disputed", "evidence": ["e1"]}]}
    assert unresolved_reading({"social_context": disputed})["reading"] == disputed
    failure = {"failed_artifact_id": "source", "rejected_output_sha256": "content"}
    assert unresolved_reading({"social_reading_failure": failure}) == {"reason": "model_reading_rejected", **failure}


def test_damaged_condition_cannot_replace_attribution_or_add_an_unseen_qualifier():
    from catalog.services.intelligence_claim_repair import apply, damaged_fields
    claim = {"text":"命题", "predicate":"约束", "claimant":"甲", "expression":"criticized_claim",
             "conditions":{"region":"江南", "time：":"春"}, "evidence":[{"exact":"江南春季出现"}]}
    bad = damaged_fields(claim)
    fix = {"id":next(iter(bad)), "field":"time", "value":"春季", "reason":"逐字见引文"}
    decision = {"action":"keep","text":"另一个命题","predicate":"改写","anchor":"江南","fixes":[fix]}
    repaired = apply(claim,decision,bad)
    assert repaired == {**claim, "conditions":{"region":"江南","time":"春季"}}
    with pytest.raises(ValidationError):
        apply(claim,{**decision, "fixes":[{**fix,"value":"冬季"}]},bad)
    assert apply(claim,{**decision, "fixes":[{**fix,"field":"unsupported","value":""}]},bad) is None
    assert apply(claim,{"action":"review","reason":"无法恢复原始限定"},bad) is None



@pytest.mark.django_db
def test_native_wiki_reuses_entity_windows_after_whole_book_context_changes(source,admin_user,settings,monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4
    import json
    from catalog import models as m
    from catalog.services.knowledge_sources import digest
    from ingestion.services.ai_client import AIResult
    settings.MAC_INTELLIGENCE_ENABLED = True
    cfg = replace(config(),reasoning={"compact_json":True,"evidence_mode":"source_span_ids_v2"})
    run = m.CurationRun.objects.create(work=source.asset.edition.work,edition=source.asset.edition,
        document_revision=source,created_by=admin_user,request_id=uuid4(),plan_version=2)
    entity_id = str(uuid4())
    proposals = [{"id":entity_id,"kind":"entity","payload":{"kind":"concept","label":"概念甲"},"dependencies":[]}]
    for i in range(2):
        artifact = runner._save_artifact(run,2,f"window:{i}",{"chapter_path":[f"章节{i}"]},
            {"summary":f"窗口{i}的论证","questions":[],"assertions":[],"entities":[]})
        proposals.append({"id":str(uuid4()),"kind":"assertion","payload":{"text":f"命题{i}","evidence":[]},
            "source_artifact_id":str(artifact.pk),"dependencies":[entity_id]})
    calls = []
    def generate(cfg,prompt,data,schema):
        packet = json.loads(data)
        calls.append(packet["destination"]["identity"][0])
        return AIResult({"covered_assertion_ids":[x["id"] for x in packet["assertions"]],
                         "patches":[{"operation":"none","text":"","reason":"测试中缺少写入证据","assertion_ids":[]}]},
                        cfg.provider,cfg.model,runner.PROMPT_VERSION,1,1,{})
    monkeypatch.setattr(runner,"map_analysis",generate)
    def fold(text):
        return SimpleNamespace(unit="fold:1",output={"summary":text},output_hash=digest({"summary":text}))
    runner.compile_wiki(run,proposals,cfg,None,synthesis=fold("综合一"))
    assert calls.count("work")==2 and calls.count("entity")==2
    calls.clear()
    runner.compile_wiki(run,proposals,cfg,None,synthesis=fold("综合一"))
    assert not calls
    runner.compile_wiki(run,proposals,cfg,None,synthesis=fold("综合二"))
    assert calls==["work","work"]


def test_section_passages_preserve_opening_and_end_before_next_role():
    from catalog.services.retrieval.section_recall import requested_roles, section_ranges

    pages = [(1, "目录\n序言 …… 12"), (2, "序\n作者的话"), (3, "书名\n原文"),
             (4, "序\n续上页"), (5, "书名\n署名"), (6, "前\n言\n作者的话"), (7, "致谢\n原文")]
    assert list(section_ranges(pages, requested_roles("请依据序言说明"))) == [(2,5,"foreword")]
    assert list(section_ranges(pages, requested_roles("请依据前言说明"))) == [(6,6,"preface")]
    assert not requested_roles("按正文的论证顺序说明")
    assert not list(section_ranges([(2,"序\n文字"),(40,"正文")], {"foreword"}))


def test_review_passage_keeps_both_source_spans_and_gap():
    from types import SimpleNamespace
    from catalog.services.social_science_evaluation import _evidence_segments

    page = "作者原话\n\n译者按语"
    row = {"start_offset":2, "end_offset":9, "text":page[2:9]}
    spans = [SimpleNamespace(start_offset=0,end_offset=4,original_text=page[:4],pk="a"),
             SimpleNamespace(start_offset=6,end_offset=10,original_text=page[6:],pk="b"),
             SimpleNamespace(start_offset=2,end_offset=9,original_text="同版错误文本",pk="stale")]
    segments, gaps = _evidence_segments(row,spans)
    assert segments == [{"start_offset":2,"end_offset":4,"evidence_span_id":"a"},
                        {"start_offset":6,"end_offset":9,"evidence_span_id":"b"}]
    assert gaps == [[4,6]]


def test_scanned_page_bookmark_needs_an_unambiguous_destination_and_opening():
    from types import SimpleNamespace
    from catalog.services.outline_gap_evidence import resolve_bookmarked_gaps

    raw = "12\n\n信 任\n\n这段正文也讨论信任。"
    page = SimpleNamespace(text=raw, content_hash="hash", printed_label="12")
    gap = {"title": "信任", "printed_label": "12", "page": None}
    mark = {"title": "信任", "page": 35, "level": 2}
    headings = []
    pending, proof = resolve_bookmarked_gaps([gap], [mark], {35: page}, {35: 500}, headings)
    assert not pending and proof[0]["exact"] == "信 任"
    assert raw[proof[0]["start"]:proof[0]["end"]] == proof[0]["exact"]
    assert headings[0]["level"] == 2
    for marks, pages in (([mark, mark], {35: page}), ([mark], {35: page, 36: page}),
                         ([{**mark, "page": 34}], {35: page})):
        pending, proof = resolve_bookmarked_gaps([gap], marks, pages, {35: 500}, [])
        assert pending == [gap] and not proof


def test_midpage_bookmark_requires_a_unique_isolated_ocr_line():
    from types import SimpleNamespace
    from catalog.services.outline_gap_evidence import resolve_bookmarked_gaps

    page = SimpleNamespace(text="上一段正文。" * 65 + "\n\n脱域\n\n这里讨论脱域的含义。",
        content_hash="page", text_source="ocr", printed_label="18",
        geometry={"schema":1, "coordinate_space":"pymupdf_unrotated", "page_rect":[0,0,100,100],
                  "crop_box":[0,0,100,100], "rotation":0, "rotation_matrix":[1,0,0,1,0,0]},
        blocks=[{"text":"上一段正文。","bbox":[10,30,90,33]}, {"id":"title","text":"脱域","bbox":[45,42,55,47]},
                {"text":"这里讨论脱域的含义。","bbox":[10,53,90,58]}])
    gap = {"title":"脱域", "page":27, "reason":"heading_text_not_unique"}
    mark = {"title":"脱域", "page":27, "level":2}
    def resolve(marks, reviewed):
        return resolve_bookmarked_gaps([gap], marks, {27:page}, {27:300}, [], reviewed_pages=reviewed)
    pending, proofs = resolve([mark], {27})
    assert not pending and proofs[0]["layout"]["block_id"] == "title"
    assert page.text[proofs[0]["start"]:proofs[0]["end"]] == "脱域"
    assert resolve([mark,mark], {27}) == ([gap], [])
    assert resolve([mark], set()) == ([gap], [])
    page.blocks[-1]["bbox"][1] = 47
    assert resolve([mark], {27}) == ([gap], [])
    page.blocks[-1]["bbox"][1] = 53
    page.text += "\n脱域"
    assert resolve([mark], {27}) == ([gap], [])


def test_confirmed_outline_keeps_footnote_marker_outside_title_and_raw_width():
    from types import SimpleNamespace
    from catalog.services.outline_gap_evidence import resolve_bookmarked_gaps, verified_opening

    page = SimpleNamespace(text="第一版序言①\n正文中也会提到第一版序言。", printed_label="1", content_hash="source")
    gap = {"title": "第一版序言", "page": 14, "outline_id": "a"}
    original = {"title": "第一版序言", "pdf_page": 14, "id": "a", "level": 1,
                "source": "printed_contents", "calibration_status": "confirmed"}
    pending, proofs = resolve_bookmarked_gaps([gap], [], {14: page}, {14: 0}, [],
        confirmed_nodes=[original], reviewed_pages={14})
    assert not pending and proofs[0]["confirmed_outline"]["outline_id"] == "a"
    assert proofs[0]["exact"] == page.text[:5]
    assert verified_opening("五、群体层次分析法（GAHP)\n正文", "五、群体层次分析法（GAHP）") == (0, len("五、群体层次分析法（GAHP)"))


def test_repeated_overflow_only_splits_complete_paragraphs_without_changing_source():
    from catalog.services.intelligence_adaptive import preventive_cut, remember_output_limit

    history = {}
    rows = [{"page_number": 5, "start": n * 4, "end": (n + 1) * 4, "text": text, "kind": "paragraph"}
            for n, text in enumerate(("甲的观点", "有条件。", "乙反对。", "见原文。"))]
    remember_output_limit(history, "section", rows[:2])
    remember_output_limit(history, "section", rows[:3])
    assert preventive_cut(history["section"], rows) is None
    remember_output_limit(history, "section", rows[1:3])
    cut = preventive_cut(history["section"], rows)
    assert cut == 2
    assert rows[:cut] + rows[cut:] == rows
    assert rows[cut - 1]["end"] == rows[cut]["start"]
    assert preventive_cut(history["section"], [{**row, "text": "还未结束"} for row in rows]) is None
    assert preventive_cut(history["section"], [{**row, "kind": "footnote"} for row in rows]) is None


def test_output_limit_replans_one_raw_item_only_with_evidence_from_the_same_kind():
    from catalog.services.intelligence_adaptive import preventive_ranges, remember_output_limit

    text = "条件甲成立。”结论乙适用。"
    row = {"page_number": 5, "start": 15, "end": 15 + len(text), "kind": "unresolved", "text": text}
    history = {}
    for page in (1, 2):
        remember_output_limit(history, "group", [{**row, "page_number": page, "kind": "paragraph"}])
    assert preventive_ranges(history["group"], [row]) is None
    for page in (3, 4):
        remember_output_limit(history, "group", [{**row, "page_number": page}])
    left, right = preventive_ranges(history["group"], [row])
    assert left[0]["text"] == "条件甲成立。”" and right[0]["text"] == "结论乙适用。"
    assert left[0]["start"] == row["start"] and right[0]["end"] == row["end"]
    assert left[0]["end"] == right[0]["start"] == row["start"] + len(left[0]["text"])
    assert preventive_ranges(history["group"], [{**row, "text": "甲" * len(text)}]) is None


def test_qualifier_schema_constrains_time_roles_in_single_and_batch_decoding():
    from catalog.services.intelligence_social import schema, batch_reading_schema
    from ingestion.services.ai_client import AIInvalidOutput, _validate_schema
    single = schema(["e1"])["properties"]
    batch = batch_reading_schema([{"id":"c0", "evidence":["e1"]}], set())
    nested = batch["properties"]["results"]["items"]["properties"]["reading"]["properties"]
    qualifier = {"id":"q", "target_id":"claim", "kind":"condition", "text":"限定", "scope":"命题",
                 "evidence":["e1"], "semantic_status":"supported", "reason":"原文", "time_role":None, "interval":None}
    for fields in (single, nested):
        rule = fields["qualifiers"]["items"]
        _validate_schema(qualifier, rule)
        _validate_schema({**qualifier, "kind":"time", "time_role":"fieldwork"}, rule)
        for invalid in ({**qualifier, "time_role":"fieldwork"}, {**qualifier, "kind":"time"},
                        {**qualifier, "interval":{"start":2000, "end":2010}}):
            with pytest.raises(AIInvalidOutput):
                _validate_schema(invalid, rule)


def test_folded_contents_title_needs_a_unique_raw_opening_and_sibling_level():
    from types import SimpleNamespace
    from catalog.services.outline_gap_evidence import resolve_printed_openings
    from catalog.services.knowledge_sources import digest

    title = "附录二：学术史中的\n\n限定条件"
    def page(text):
        return SimpleNamespace(text=text, content_hash=digest(text), printed_label="")
    pages = {2: page("附录一：目录项…12\n\n附录二：学术史中的\n\n限定条件……31"), 33: page(title+"\n\n来源。")}
    gap = {"title":"限定条件","reason":"outline_target_unresolved","contents_page":2,"printed_label":"31"}
    headings = [{"title":"附录一：目录项","start":70,"level":2}]
    pending, receipts = resolve_printed_openings([gap], pages, {2:10,33:310}, headings, {33})
    assert not pending and headings[-1]["level"] == 2 and headings[-1]["title"] == title
    toc = receipts[0]["contents"]
    assert pages[2].text[toc["start"]:toc["end"]] == toc["exact"]
    pages[34] = page(title)
    assert resolve_printed_openings([gap], pages, {2:10,33:310,34:390}, headings, {33}) == ([gap], [])


@pytest.mark.django_db
def test_native_projection_scan_follows_active_outline_even_before_reparse(source):
    from catalog.models import DocumentOutlineRevision, Edition
    from catalog.services.discovery_indexing import _with_current_structure
    from catalog.services.knowledge_sources import build_structure
    from tests.v304_helpers import activate_catalog_revision

    edition = source.asset.edition
    edition.state = "published"
    edition.save(update_fields=["state"])
    activate_catalog_revision(edition, reader_asset=source.asset, document_revision=source)
    structure = build_structure(source)
    def selected():
        return _with_current_structure(Edition.objects.filter(pk=edition.pk)).get().current_structure_id
    assert selected() == structure.pk
    previous = structure.outline_revision
    DocumentOutlineRevision.objects.filter(pk=previous.pk).update(is_active=False)
    DocumentOutlineRevision.objects.create(document_revision=source, asset=source.asset, revision=2,
        is_active=True, nodes=previous.nodes, source_checksum=previous.source_checksum)
    assert selected() is None
    new_structure = build_structure(source)
    assert new_structure.pk != structure.pk and selected() == new_structure.pk


def test_observed_preface_uses_original_title_separately_from_indexed_path():
    from catalog.services.retrieval.section_recall import opening_marker, attach_observed_sections
    marker = opening_marker("23\n\n前\n\n言\n\n论述")
    assert marker == ("preface","前\n\n言",4,8)
    fact = {"exact":marker[1], "page":5, "last_page":8}
    rows = [{"document_revision_id":"original","pdf_page":7,"chapter_path":["前页图注"]},
            {"document_revision_id":"translation","pdf_page":7,"chapter_path":["另一版标题"]}]
    attach_observed_sections(rows, {"original":{7:fact}})
    assert rows[0]["section_title"] == marker[1] and rows[0]["source_outline_path"] == ["前页图注"]
    assert "observed_section" not in rows[1]


def test_overlap_never_counts_as_new_evidence_and_survives_neighbour_repartition():
    from catalog.services.intelligence_adaptive import boundary_context
    from catalog.services.intelligence_source_spans import prepare
    def entry(left, text, group="章一"):
        return {"group":group, "chapter_path":[group], "ranges":[{"page_number":4, "kind":"paragraph",
                "start":left,"end":left + len(text),"text":text}]}
    before, current = entry(0,"甲所批评的是"), entry(6,"乙的观点。")
    plan = [before,current,entry(11,"丙说",group="章二")]
    overlap = boundary_context(plan,1)
    assert overlap == [{"side":"before","page_number":4,"start":0,"end":6,"text":"甲所批评的是"}]
    assert boundary_context([entry(0,"甲所"),entry(2,"批评的是"),*plan[1:]],2) == overlap
    packet, schema = prepare({"ranges":current["ranges"],"neighbor_context":overlap},runner.ANALYSIS_SCHEMA)
    assert packet["neighbor_context"] == overlap
    assert all(span["start"] >= 6 for span in packet["source_spans"])


def test_generated_chapter_synopsis_requires_a_matching_body_observation():
    from types import SimpleNamespace
    from catalog.services.document_structure import reconcile_outline_gaps
    title = "第八章分析了村庄的礼物交换如何改变。这里分别考察家庭背景、同辈关系、流动经历与长期的社会变化。"
    page = SimpleNamespace(text=title, content_hash="hash", page_number=3, printed_label="1")
    gap = {"outline_id":"g", "page":3, "title":title, "reason":"generated_heading_requires_review"}
    node = {"id":"g", "pdf_page":3, "title":title, "source":"generated_heading", "calibration_status":"generated"}
    row = {"label":"text", "ref":"#/texts/2", "prov":[{"page_no":3}], "segments":[(page,0,len(title))]}
    def reconcile(nodes, rows):
        return reconcile_outline_gaps([gap], [], rows, [page], [3,3], outline_nodes=nodes)
    pending, verified = reconcile([node], [row])
    assert pending == [] and verified[0]["observed_role"] == "paragraph" and verified[0]["exact"] == title
    assert reconcile([{**node,"calibration_status":"confirmed"}], [row]) == ([gap], [])
    assert reconcile([node], [{**row,"label":"reference"}]) == ([gap], [])
    assert reconcile([node], [row,row]) == ([gap], [])


def test_section_context_requires_a_high_ranked_body_and_same_verified_revision():
    from catalog.services.retrieval.section_recall import retain_section_context
    fact = {"document_revision_id":"a", "page":4, "last_page":9, "role":"foreword"}
    def row(i, page, revision="a"):
        return {"id":str(i), "document_revision_id":revision, "pdf_page":page,
                "observed_section":{**fact,"document_revision_id":revision}}
    body, opening, closing = row(0,6), row(8,4), row(9,9)
    rows = [body,*[row(i,15,"b") for i in range(1,8)],row(10,18,"b"),closing,opening]
    pairs = {("a",4,9,"foreword"):("8","9")}
    ranked = retain_section_context(rows, pairs)
    assert ranked[:8] == rows[:8] and ranked[8:] == [opening,closing,rows[8]]
    assert retain_section_context([*rows[1:],body], pairs) == [*rows[1:],body]


def test_required_evidence_retry_leaves_unanswerable_windows_and_prior_schema_intact():
    from catalog.services.intelligence_compact import wire_schema
    from catalog.services.intelligence_source_spans import prepare, retry_evidence_schema
    _, canonical = prepare({"ranges":[{"text":"残句","start":10,"end":12,"page_number":7}]},runner.ANALYSIS_SCHEMA)
    for schema, name, field in [(canonical,"assertions","evidence"),(wire_schema(canonical),"claims","ev")]:
        retry = retry_evidence_schema(schema)["properties"][name]
        assert "minItems" not in retry
        assert retry["items"]["properties"][field]["minItems"] == 1
        assert "minItems" not in schema["properties"][name]["items"]["properties"][field]


def test_parser_double_dash_offsets_remain_raw_and_ambiguous_alignment_is_rejected():
    from catalog.services.document_structure import align_text
    raw = "原文列出社会——文化机制。"
    assert align_text(raw, "社会--文化机制") == (4,12)
    assert align_text(raw + "社会--文化机制", "社会--文化机制") is None
    assert align_text("x——y 和 1——2", "x--y") is None
    assert align_text("x——y 和 1——2", "1--2") is None


def test_whole_book_scope_cannot_be_shortened_by_extra_page_fields():
    from types import SimpleNamespace
    revision = SimpleNamespace(asset=SimpleNamespace(page_count=23))
    assert runner.validate_scope(revision, {"mode":"whole","start":1,"end":23})["mode"] == "whole"
    for scope in ({"mode":"whole","end":2},{"mode":"whole","start":True}):
        with pytest.raises(ValidationError):
            runner.validate_scope(revision, scope)


def test_corpus_receipt_uses_subscription_owner_and_current_layout(source, admin_user):
    from uuid import uuid4
    from catalog.models import CurationRun,KnowledgeCompilation
    from catalog.services.knowledge_sources import build_structure
    from catalog.services.social_science_acceptance import _curation_gate
    from tests.v304_helpers import activate_catalog_revision
    edition = source.asset.edition
    edition.state = "published"
    edition.save(update_fields=["state"])
    activate_catalog_revision(edition,reader_asset=source.asset,document_revision=source)
    structure = build_structure(source)
    attributes = {"document_revision":source,"work":edition.work,"edition":edition,
                  "created_by":admin_user,"scope":{"mode":"whole"},"structure":structure}
    CurationRun.objects.create(**attributes, status="canceled", version=19,request_id=uuid4())
    current = CurationRun.objects.create(**attributes,status="waiting_resource",version=1,request_id=uuid4())
    KnowledgeCompilation.objects.create(edition=edition,enabled=True,scope={"mode":"whole"},
                                        latest_run=current,updated_by=admin_user)
    assert _curation_gate([source.pk])["status_counts"] == {"waiting_resource":1}
    current.status = "succeeded"
    current.save(update_fields=["status"])
    assert _curation_gate([source.pk])["ready"]
    current.scope = {"mode":"pages","start":1,"end":1}
    current.save(update_fields=["scope"])
    assert _curation_gate([source.pk])["missing_revision_count"] == 1


def test_split_toc_front_matter_needs_unique_matching_page_label_and_printed_folio():
    from types import SimpleNamespace
    from catalog.services.outline_gap_evidence import resolve_printed_openings
    def page(text, label):
        return SimpleNamespace(text=text, printed_label=label, content_hash="f"*64)
    pages = {2:page("目录\n\n自序\n001\n第一章 7","ii"), 5:page("自序\n正文。\n001","1")}
    starts = {2:10,5:100}
    gap = {"contents_page":2,"title":"自序","reason":"outline_target_unresolved","printed_label":"001"}
    original = [{"start":200,"level":1,"title":"第一章"}]
    headings = [*original, {"start":100,"level":1,"title":"自 序"}]
    pending, receipts = resolve_printed_openings([gap],pages,starts,headings,{5})
    assert not pending and len(headings)==2
    folio = receipts[0]["printed_folio"]
    assert pages[5].text[folio["start"]:folio["end"]]=="001"
    pages[6] = page("另一页\n001","1")
    assert resolve_printed_openings([gap],pages,starts,list(original),{5}) == ([gap],[])
    del pages[6]
    pages[5] = page("自序\n001 仅见于正文。","1")
    assert resolve_printed_openings([gap],pages,starts,list(original),{5}) == ([gap],[])


def test_literal_tail_of_a_window_keeps_the_continuation_outside_its_evidence():
    from catalog.services.intelligence_adaptive import cut_statement_context
    before, after = "已有记载。而制度带来的较为宽", "\n\n松的条件使行动成为可能。随后又有变化。"
    row = {"start":0,"end":len(before),"page_number":7}
    claim = {"text":"制度带来的较为宽","evidence":[{"page_number":7,"start":5,"end":len(before)}]}
    pages = {7:before+after}
    receipt = cut_statement_context(claim, [row], pages)
    assert pages[7][receipt["start"]:receipt["end"]] == "\n\n松的条件使行动成为可能。"
    assert not cut_statement_context({**claim,"text":"已有记载。"}, [row], pages)
    assert not cut_statement_context(claim, [row], {7:before+"。"})
    assert not cut_statement_context(claim, [row], {7:before})


def test_unspecified_condition_is_distinct_from_a_literal_semantic_value():
    from catalog.services.intelligence_adaptive import supported_condition_values
    result = supported_condition_values({"conditions":{"time":"unknown","region":"甲地","other":"未知"},
                                         "evidence":[{"exact":"甲地的来源未知。"}]})
    assert result == ({"region":"甲地","other":"未知"},{"time":"unknown"})


def test_numbered_entries_on_verified_contents_pages_survive_partial_navigation():
    from types import SimpleNamespace
    from catalog.services.knowledge_sources import digest
    from catalog.services.outline_gap_evidence import omitted_printed_chapters

    text = '目录\n第一章 导论  1\n第二章  29\n背景\n第三章 合作  52\n第四章 规则……82'
    pages = [SimpleNamespace(page_number=4, text=text, content_hash=digest(text), printed_label='i'),
             SimpleNamespace(page_number=8, text='第五章  99', content_hash='', printed_label='1'),
             SimpleNamespace(page_number=89, text='第四章 规则', content_hash='', printed_label='82')]
    nodes = [{'title':'第一章导论', 'contents_page':4, 'printed_label':'1', 'pdf_page':8},
             {'title':'第四章 规则', 'pdf_page':89}]
    gaps = [{'title':'第三章合作', 'contents_page':4, 'printed_label':'52'}]
    omitted, = omitted_printed_chapters(pages, nodes, gaps)
    assert (omitted['title'], omitted['printed_label'], omitted['page']) == ('第二章', '29', None)
    witness = omitted['source']
    assert text[witness['start']:witness['end']] == witness['exact'] == '第二章  29'
    assert witness['page_sha256'] == digest(text)

    from catalog.services.outline_gap_evidence import resolve_printed_openings
    heading = '第五章 制度'
    toc = SimpleNamespace(page_number=3, text='目录\n'+heading+'……99', printed_label='i',
                          content_hash=digest('目录\n'+heading+'……99'))
    body = SimpleNamespace(page_number=102, text=heading+'\n正文', printed_label='99',
                           content_hash=digest(heading+'\n正文'))
    omitted, = omitted_printed_chapters([toc, body], [{'title':'前言','contents_page':3}], [])
    pages = {3:toc, 102:body}
    starts = {3:0, 102:len(toc.text)+1}
    existing = [{"title":"第四章 规则","level":1,"start":1}]
    pending, proofs = resolve_printed_openings([omitted], pages, starts, existing.copy(), [102])
    assert not pending and proofs[0]["exact"] == heading
    body.printed_label = '98'
    pending, proofs = resolve_printed_openings([omitted], pages, starts, existing.copy(), [102])
    assert pending == [omitted] and not proofs

    def scan(n, label, raw):
        return SimpleNamespace(page_number=n, printed_label=label, text=raw, content_hash=digest(raw))
    unlabeled = {3:toc, 101:scan(101, '', '上页正文\n98'),
                 102:scan(102, '', heading+'\n开篇\n99'), 103:scan(103, '', '正文\n100')}
    pending, proofs = resolve_printed_openings([omitted], unlabeled, starts, existing.copy(), [102])
    assert not pending and [r['exact'] for r in proofs[0]['consecutive_printed_footers']] == ['98','99','100']
    unlabeled[103] = scan(103, '', '正文\n101')
    assert resolve_printed_openings([omitted], unlabeled, starts, existing.copy(), [102]) == ([omitted], [])

    scans = {3:toc, 101:scan(101, '000098.pdg', '第四章 规则98\n正文'),
             102:scan(102, '000099.pdg', '第五章\n\n制度\n开篇'),
             103:scan(103, '000100.pdg', '第五章 制度\n100\n正文')}
    pending, proofs = resolve_printed_openings([omitted], scans, starts, existing.copy(), [102])
    assert not pending and [r["folio"] for r in proofs[0]["scan_folio_alignment"]["adjacent_running_heads"]] == ["98", "100"]
    scans[101] = scan(101, '000098.pdg', '第四章 规则97\n正文')
    pending, proofs = resolve_printed_openings([omitted], scans, starts, existing.copy(), [102])
    assert pending == [omitted] and not proofs

    toc.text = '目录\n第四章规则……90\n第五章 制度\n\n…99\n第六章行动……108'
    toc.content_hash = digest(toc.text)
    nodes = [{"title":"第四章规则","contents_page":3,"printed_label":"90"},
             {"title":"第六章行动","contents_page":3,"printed_label":"108"}]
    omitted, = omitted_printed_chapters([toc], nodes, [])
    scans.update({100:scan(100,'000097.pdg','第四章规则97\n正文'),
                  101:scan(101,'000098.pdg','98\n书名'),103:scan(103,'000100.pdg','100\n书名'),
                  104:scan(104,'000101.pdg','第五章制度101\n正文')})
    anchors = [{"title":"第四章规则","start":1,"level":1},{"title":"第六章行动","start":999,"level":1},
               {"title":"第十三章概念","start":2222,"level":2}]
    pending, proofs = resolve_printed_openings([omitted], scans, starts, anchors, [102])
    assert not pending and len(proofs[0]["scan_folio_alignment"]["adjacent_running_heads"]) == 4
    assert proofs[0]["scan_folio_alignment"]["level_from_adjacent_chapters"]["level"] == 1


def test_reported_method_and_narrator_commentary_are_separate():
    from catalog.services.intelligence_social import attributed_commentary

    remark = '但问题是，批评者所提倡的方法在当地已经占主导。'
    def claim(start):
        return {'claimant':'批评者', 'expression':'direct_quote',
                'evidence':[{'page_number':5, 'start':start, 'end':start+len(remark), 'exact':remark}]}
    assert attributed_commentary(claim(0), {5:remark})['exact'] == remark
    quoted = '另一位读者写道：“' + remark + '”'
    assert attributed_commentary(claim(quoted.index(remark)), {5:quoted}) is None
    assert attributed_commentary(dict(claim(0), expression='author_claim'), {5:remark}) is None


def test_printed_contents_sequence_and_statistical_table_keep_distinct_source_roles():
    from catalog.services.outline_page_roles import count_table, flat_contents

    titles = ['第一章 家', '第二章 村', '第三章 田', '第四章 交换']
    pages = {1: '序言\n'+'\n'.join(titles), 2:'序言\n说明'}
    pages.update({i+3: title+'\n正文段落。' for i,title in enumerate(titles)})
    pages[7] = '家庭职业见下表。'
    pages[8] = 'Ⅰ.田间工作……14\nⅡ.纺织……6\nⅢ.零售……10\n总计\n30'
    proof = count_table(pages, 8)
    from catalog.services.outline_page_roles import source_leaf_ranges
    assert list(source_leaf_ranges(pages[8], proof)) == [('table', 0, len(pages[8]))]
    assert proof['table_reference']['page'] == 7 and proof['total']['exact'] == '30'
    assert [v['exact'] for v in proof['category_counts']] == ['14','6','10']
    assert count_table({**pages, 8:pages[8].replace('30','31')},8) is None
    assert count_table({**pages, 7:'这里开始新章节。'},8) is None
    receipts, gaps = flat_contents(pages)
    assert not gaps and [r['opening']['page'] for r in receipts] == [2,3,4,5,6]
    for row in receipts:
        for span in row.values():
            assert pages[span['page']][span['start']:span['end']] == span['exact']
    pages[9] = titles[2]+'\n同标题再现。'
    receipts,gaps = flat_contents(pages)
    assert [r['title'] for r in gaps] == [titles[2]]
    assert titles[2] not in [row['opening']['exact'] for row in receipts]


def test_dated_columns_keep_the_chapter_and_unrelated_page_labels():
    from catalog.services.outline_page_roles import dated_table_entry, historical_table, source_leaf_ranges

    intro = "第二章\n\n三组国家的比较。\n\n"
    data = "I. 一组\nⅡ. 二组\nⅢ. 三组\n75\n稳定\n稳定\n脱离\n脱离\n俄国……1923\n英国…\n1925\n1931\n美国……1933"
    text = intro + data + "\n\n下一段论证。"
    proof = historical_table(text, 87)
    assert text[proof["start"]:proof["end"]] == data
    assert [(kind, text[a:b]) for kind, a, b in source_leaf_ranges(text, proof)] == [
        ("paragraph", "第二章"), ("paragraph", "三组国家的比较。"), ("table", data), ("paragraph", "下一段论证。")]
    def contained(title, label):
        return dated_table_entry({"contents_page": 87, "title": title, "printed_label": label}, {87: proof}, {87: text})
    assert contained("俄国……1923 英国", "1925")
    assert not contained("第二章", "1925") and not contained("英国", "275")
    assert historical_table(text.replace("脱离\n脱离", "脱离\n含义不同"), 87) is None


def test_slash_contents_use_the_printed_delimiter_and_scan_continuations():
    from types import SimpleNamespace
    from catalog.services.outline_slash_contents import printed_slash_pages, missing_slash_rows
    texts = {12: "目录\n第一章\n研究对象/1\n第一节 材料 /3\n第二节 来源/8  8\n第三节 原则/12  2",
             13: "第二章 比较/22\n第一节 新材料/22", 14: "正文中的 1/2 和 3/4"}
    rows = printed_slash_pages(texts)
    assert list(rows) == [12, 13]
    assert rows[12][0]["title"] == "第一章研究对象"
    assert rows[12][-1]["printed_label"] == "12" and rows[12][-1]["additional_digits"] == "2"
    pages = [SimpleNamespace(text=text, page_number=n, printed_label="") for n, text in texts.items()]
    pending = missing_slash_rows(pages, [], [])
    assert len(pending) == 6
    for row in pending:
        span = row["source"]
        assert texts[row["contents_page"]][span["start"]:span["end"]] == span["exact"]
    assert missing_slash_rows(pages, [], pending) == []


def test_only_wholly_uncited_batches_can_replan_after_a_failed_model_retry():
    from catalog.services.intelligence_source_spans import missing_batch_evidence
    blank = {"t": "测试命题", "ev": []}
    assert missing_batch_evidence({"claims": [blank, blank]})
    assert missing_batch_evidence({"assertions": [{"text": "甲", "evidence": []}, {"text": "乙", "evidence": []}]})
    assert not missing_batch_evidence({"claims": [blank, {**blank, "ev": [{"s": ["s1"]}]}]})
    assert not missing_batch_evidence({"claims": [blank]})
    assert not missing_batch_evidence({"claims": []})
