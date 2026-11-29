from uuid import uuid4

import pytest
from rest_framework.exceptions import ValidationError

from catalog.services.intelligence_sentence_pipeline import _draft, _page_ranges
from catalog.services.intelligence_sentence_reading import (
    decode,
    packets,
    sentence_rows,
    voice_label,
    voice_packet,
)


def test_all_nonblank_source_characters_and_unicode_positions_survive_packet_limits():
    pages = [
        (1, "甲：🌱问题？乙说：“条件现已改变。”还有一段" + "原文" * 50 + "。"),
        (2, "\n新页。"),
    ]
    rows = list(sentence_rows(pages, max_chars=18))
    for number, text in pages:
        pg = [row for row in rows if row.page == number]
        assert "".join(row.text for row in pg).strip() == text.strip()
        assert all(text[row.start : row.end] == row.text for row in pg)
    groups = list(packets(rows, chars=35, count=2))
    assert [i for left, right in groups for i in range(left, right)] == list(
        range(len(rows))
    )


def test_named_speaker_requires_a_source_mention_and_does_not_cross_missing_pages():
    rows = list(
        sentence_rows(
            [
                (1, "林青认为，这个条件成立。后来的例子也符合。"),
                (3, "在当地观察到另一种情况。"),
            ]
        )
    )
    claims, held = decode(rows, ["R|林青", "+", "+"])
    assert claims[0]["sentences"] == [0, 1] and len(held) == 1
    p = _draft(claims[0], rows, uuid4())
    assert p["social_context"]["attributions"][0]["speech_mode"] == "paraphrase"
    assert [frame["reason"] for frame in p["social_context"]["attributions"]] == [
        "本文作者",
        "林青",
    ]
    ungrounded, issues = decode(rows, ["R|假姓名", "B", "B"])
    assert not ungrounded and issues[0]["sentence"] == 0


def test_role_options_exclude_known_authors_and_duplicate_sentinel_names():
    rows = list(sentence_rows([(1, "甲作者提到林青。"), (2, "随后说明方法。")]))
    _, schema = voice_packet(rows, [["甲作者", "林青", "作者"], []], 1, 2, ["甲作者"])
    choices = schema["properties"]["1"]["enum"]
    assert "甲作者" not in choices and choices.count("作者") == 1 and "林青" in choices
    assert voice_label("林青") == "R|林青"


def test_conflicting_even_fully_enclosed_chapters_are_not_silently_omitted():
    root, first, second = "全书", "节一", "节二"
    assert _page_ranges(
        "甲乙丙丁戊", [(1, 3, first), (2, 3, first), (3, 4, second)], root
    ) == [(0, 1, root), (1, 3, first), (3, 4, second), (4, 5, root)]
    with pytest.raises(ValidationError, match="重叠"):
        _page_ranges("甲乙丙丁戊", [(1, 5, first), (2, 3, second)], root)


def test_numeric_image_reading_requires_unique_text_from_the_same_page():
    from catalog.services.intelligence_image_witness import locate_numeric_lines

    row = {
        "text": "在那里从90年代中期开始调查。",
        "confidence": 0.95,
        "bbox": [0.2, 0.4, 0.5, 0.1],
    }
    text = "在那里从!#年代中期开始调查。随后离开。"
    located = locate_numeric_lines(text, row)
    assert len(located) == 1 and located[0]["reading"] == "90年代"
    assert (
        text[located[0]["source_start"] : located[0]["source_end"]]
        == located[0]["source_exact"]
    )
    assert not locate_numeric_lines(text * 2, row)
    assert not locate_numeric_lines(text, dict(row, confidence=0.55))


def test_named_study_and_its_anaphor_remain_distinct_from_material_supplied_by_context():
    from catalog.services.intelligence_source_context import (
        TITLE_NAME,
        surrounding,
        possible_heading,
    )

    rows = list(
        sentence_rows(
            [(1, "有人在林青教授的研究中看到了两个变化。这种变化在当地仍可观察。")]
        )
    )
    assert "林青" in {m.group(1) for m in TITLE_NAME.finditer(rows[0].text)}
    claim = {"sentences": [1], "speakers": [], "attribution_evidence": []}
    p = _draft(claim, rows, uuid4())
    surrounding(p, rows, 1)
    assert [(e["stance"], e["segments"][0]["start"]) for e in p["evidence"]] == [
        ("supports", rows[1].start),
        ("context", rows[0].start),
    ]
    assert possible_heading("一、区域调查", {"一、区域调查"})
    assert not possible_heading("情况变了。", set())


def test_closed_voice_options_require_explicit_nested_speech_and_retain_separate_interpretation():
    from catalog.services.intelligence_source_context import (
        closed_roles,
        explicit_speaker,
    )

    roles, nested = closed_roles(
        {"n0": "林青", "n1": "周敏"}, {"s1": {"exact": "林青在实地研究中提到了周敏。"}}
    )
    assert roles["转述 林青"] == ("reports", "n0")
    assert roles["作者解读 林青"] == ("interprets", "n0")
    assert nested == {}
    assert explicit_speaker("正如林青所说，意见不同。", ("本文作者", "林青"))
    assert not explicit_speaker("我认为林青的研究还需要比较。", ("本文作者", "林青"))
    assert not explicit_speaker("林青走访周敏。", ("本文作者", "周敏"))
    _, nested = closed_roles(
        {"n0": "林青", "n1": "周敏"}, {"s1": {"exact": "林青引用了周敏的访谈。"}}
    )
    assert nested["周敏"] == "n1"


def test_shared_review_uses_loaded_local_weights_and_actual_context_only():
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from ingestion.services.ai_client import (
        AIClient,
        AIConfigurationError,
        AIProviderRateLimited,
    )

    client = AIClient.__new__(AIClient)
    client.config = SimpleNamespace(
        base_url="http://127.0.0.1:11434",
        public_endpoint=False,
        api_key="",
        capability="",
    )
    client._http_client = MagicMock()
    response = client._http_client.return_value.__enter__.return_value.get.return_value
    response.json.return_value = {
        "models": [
            {
                "name": "study",
                "context_length": 4096,
                "expires_at": (
                    datetime.now(timezone.utc) + timedelta(minutes=3)
                ).isoformat(),
            }
        ]
    }
    options, retention = client._resident_ollama_options("study")
    assert (
        options == {"num_ctx": 4096} and 45 <= int(retention["keep_alive"][:-1]) <= 180
    )
    with pytest.raises(AIProviderRateLimited):
        client._resident_ollama_options("another")
    client.config.base_url = "https://example.com"
    with pytest.raises(AIConfigurationError):
        client._resident_ollama_options("study")


def test_inline_named_source_in_second_clause_does_not_own_the_first_claim():
    from catalog.services.intelligence_source_context import reported_clause

    rev = uuid4()
    row = list(
        sentence_rows(
            [
                (
                    2,
                    "这类安排，不仅增加记录，而且，如研究员林青所说，还是通勤成本上升的原因。",
                )
            ]
        )
    )[0]
    draft = _draft(
        {"sentences": [0], "attribution_evidence": [0], "speakers": ["林青"]},
        [row],
        rev,
    )
    result = reported_clause(draft, row, rev)
    assert result["text"] == "这类安排是通勤成本上升的原因。"
    assert result["social_context"]["attributions"][0]["speech_mode"] == "paraphrase"
    for evidence in result["evidence"]:
        for seg in evidence["segments"]:
            assert row.text[seg["start"] : seg["end"]] == seg["exact"]
            if "增加记录" in seg["exact"]:
                assert evidence["stance"] == "context"


def test_assessment_preserves_an_authors_exception_and_a_date_from_the_previous_rubric():
    from catalog.management.commands.audit_reading_checkpoints import grade

    reported = {
        "id": "1",
        "voice": ["本文作者", "林青"],
        "body": "某年只开放一个入口。",
        "mode": ["paraphrase", "paraphrase"],
    }
    narrator = {
        "id": "2",
        "voice": ["本文作者"],
        "body": "山区另有一个入口。",
        "mode": ["author_analysis"],
    }
    criterion = [1, "林青／本文作者转述", "只有一个入口，作者补充山区例外。"]
    assert grade(criterion, [reported, narrator], "王明")["grade"] == "完整"
    result = grade(
        criterion, [reported, narrator], "王明", "要保留 80 年代中期的界限。"
    )
    assert result["grade"] == "部分" and result["missing_dates"] == ["80年代中期"]


def test_mentioning_both_names_does_not_reverse_a_secondary_citation():
    from catalog.services.intelligence_source_context import nested_direction

    source = "林青引用了周敏对当地人的访谈。"
    assert nested_direction("林青", "周敏", source)
    assert not nested_direction("周敏", "林青", source)
    assert nested_direction("Green", "Wang", "Wang, as cited in Green")


def test_missing_optional_model_continues_with_same_local_reader_and_resumes_its_receipt():
    from dataclasses import dataclass
    from types import SimpleNamespace
    from unittest.mock import MagicMock, patch
    from catalog.services.intelligence_source_context import (
        _review_receipt,
        nested_direction,
    )
    from ingestion.services.ai_client import AIResidentUnavailable

    @dataclass
    class Config:
        base_url: str
        max_output_tokens: int = 900
        public_endpoint: bool = False

    preferred = Config("http://localhost:11434")
    primary = Config("http://127.0.0.1:8093")
    run = SimpleNamespace(artifacts=MagicMock())
    saved = run.artifacts.filter.return_value.exists
    saved.return_value = False
    args = (run, preferred, primary, None, "discourse:x", {}, "", {})
    with (
        patch(
            "catalog.services.intelligence_source_context.fits_input", return_value=True
        ),
        patch("catalog.services.intelligence._model_artifact") as model,
    ):
        model.side_effect = [AIResidentUnavailable("unloaded"), "local receipt"]
        assert _review_receipt(*args) == "local receipt"
        assert [call.args[2] for call in model.call_args_list] == [
            "discourse:x",
            "discourse:x:primary",
        ]
        assert model.call_args.args[6].base_url == primary.base_url
        saved.return_value = True
        model.reset_mock()
        model.side_effect = ["local receipt"]
        assert _review_receipt(*args) == "local receipt"
        assert model.call_count == 1 and model.call_args.args[2].endswith(":primary")
    assert not nested_direction("", "林青", "报道援引了林青。")
    assert not nested_direction("林青", "周敏", "周敏被林青批评。")
    assert nested_direction("林青", "周敏", "周敏被林青引用。")


def test_interpreted_parallel_list_keeps_all_source_items_and_requires_one_named_antecedent():
    from catalog.services.intelligence_reported_lists import interpreted_list

    rows = list(
        sentence_rows(
            [
                (
                    1,
                    "这可见于周敏教授的研究。他的研究给出两点，将数量放在前面；将时间放在后面。另有一种解释。",
                )
            ]
        )
    )
    payload = {
        "social_context": {
            "attributions": [
                {"reason": "本文作者", "speech_mode": "author_analysis"},
                {"reason": "周敏", "speech_mode": "paraphrase"},
            ]
        }
    }
    got = interpreted_list(rows, 1, payload, uuid4())
    assert got and len([e for e in got["evidence"] if e["stance"] == "supports"]) == 2
    assert "另有" not in got["text"]
    payload["social_context"]["attributions"][1]["reason"] = "张三"
    assert not interpreted_list(rows, 1, payload, uuid4())


def test_printed_date_requires_two_matching_flanks_and_keeps_the_original_quote():
    from catalog.services.intelligence_image_witness import recover_printed_dates

    row = list(sentence_rows([(3, '调查始于9"年代中期之前，访谈共做了六次。')]))[0]
    proof = dict(
        readers_agree=True,
        second_confidence=0.98,
        source_start=0,
        source_end=len(row.text),
        reading="80年代",
        image_text="调查始于80年代中期之前，访谈共做了六次。",
        second_text="调查始于80年代中期之前，访谈共做了六次。",
        pdf_sha256="fixed source",
        bbox=[0, 0.1, 0.2, 0.3],
        second_reader="independent",
    )
    corrected, observations = recover_printed_dates(row, [proof])
    assert corrected.startswith("调查始于80年代") and observations[0]["start"] == 4
    claim = {"sentences": [0], "speakers": [], "attribution_evidence": []}
    built = _draft(claim, [row], uuid4(), printed_lines={3: [proof]})
    assert (
        "80年代" in built["text"]
        and built["evidence"][0]["segments"][0]["exact"] == row.text
    )
    assert recover_printed_dates(
        row, [dict(proof, second_text="另有80年代的记录。")]
    ) == (row.text, [])
    assert recover_printed_dates(row, [dict(proof, source_start=18)]) == (row.text, [])


def test_enumerated_rubric_requires_a_record_for_every_list_item():
    from catalog.management.commands.audit_reading_checkpoints import (
        criterion_clauses,
        grade,
    )

    rubric = ["本文作者", "调查阶段分为登记、访谈、复访。"]
    assert criterion_clauses(rubric[-1]) == [
        "调查阶段分为登记",
        "调查阶段分为访谈",
        "调查阶段分为复访",
    ]
    record = {
        "id": "s1",
        "voice": ["本文作者"],
        "body": "第一步是登记。",
        "mode": ["author_analysis"],
    }
    assert grade(rubric, [record, None, None], "李老师")["grade"] == "部分"


def test_english_secondary_references_and_orphaned_continuations_reach_context_review():
    from catalog.services.intelligence_source_context import candidates

    rows = list(
        sentence_rows(
            [
                (
                    1,
                    "Moreover, earlier regional findings differ. These field studies are both cited\nin Green 2010.",
                )
            ]
        )
    )
    assert candidates(rows, [[], []]) == [[1]]
    assert candidates(rows, [[], []], unlinked={0}) == [[0, 1]]


def test_explicit_secondary_bibliography_on_the_selected_claim_determines_fieldwork_roles():
    from catalog.services.intelligence_source_context import secondary_source_reading

    rows = list(
        sentence_rows(
            [
                (
                    1,
                    "Field studies found a different pattern (Brown 1980, Gray 1982, both cited in Reed 2004).",
                )
            ]
        )
    )
    segment = {"s1": rows[0].source()}
    result = secondary_source_reading({"focus": "s1"}, segment, ["s1"], uuid4())
    people = result["social_context"]["attributions"]
    assert people[1]["reason"].startswith("Reed 2004")
    assert [r["parent_id"] for r in people[2:]] == ["a2", "a2"]
    assert all(w in result["text"] for w in ("Brown", "Gray", "Reed"))


def test_opposed_categories_in_an_example_are_not_a_person():
    from catalog.services.intelligence_sentence_reading import example_label

    assert example_label("静与动", "例如快与慢，静与动等，这是两种分类。")
    assert not example_label("林和周", "林和周共同指出，两者不同。")


def test_nested_judgment_keeps_argument_and_quotation_separate():
    from catalog.services.intelligence_reported_lists import quoted_judgments
    from catalog.management.commands.audit_reading_checkpoints import grade

    row, = sentence_rows([(3, "周原教授就认为，研究依赖观察，正如李青所说的记录需要反复核对。")])
    frames = [[{"reason": "本文作者"}, {"reason": "周原"}]]
    own, nested = quoted_judgments(row, frames, uuid4())
    assert own["text"] == "研究依赖观察"
    assert nested["text"] == "记录需要反复核对。"
    assert [x["reason"] for x in nested["social_context"]["attributions"]] == ["本文作者", "周原", "李青"]
    reversed_reading = [[{"reason": "本文作者"}, {"reason": "李青"}]]
    assert quoted_judgments(row, reversed_reading, uuid4())[1]["social_context"]["attributions"][-1]["reason"] == "李青"
    assert not quoted_judgments(row, [], uuid4())
    rule = ["周原／引李青／本文作者转述", "研究依赖观察，并援引李青关于反复核对的说法。"]
    records = [{"id": str(i), "body": p["text"], "voice": [x["reason"] for x in p["social_context"]["attributions"]],
                "mode": ["paraphrase"]} for i,p in enumerate((own, nested))]
    assert grade(rule, records, "本文作者")["grade"] == "完整"
    assert grade(rule, records[::-1], "本文作者")["grade"] == "部分"



def test_an_unreadable_example_and_a_qualification_are_distinguished():
    from catalog.services.intelligence_reported_lists import separable_list_item

    claim = {"sentences": [0, 1]}
    standalone = list(sentence_rows([(2, "第二，参与率下降。在上世纪@#年代有一次调查。")]))
    qualified = list(sentence_rows([(2, "第二，参与率下降。不过，这个判断只适用于@#年代。")]))
    assert separable_list_item(standalone, claim)
    assert not separable_list_item(qualified, claim)

def test_complete_source_list_uses_the_ordered_items_and_skips_a_disputed_attribution():
    from catalog.services.intelligence_reported_lists import author_lists

    revision = uuid4()
    rows = list(sentence_rows([(3, "调查可分为三项。第一，登记人口。当地采用纸本。第二，逐户访谈。第三，核对缺项。")]))
    readings = [(i, _draft({"sentences":[i], "attribution_evidence":[], "speakers":[]}, rows, revision), i)
                for i in [0, 1, 3, 4]]
    _, payload, _, sources = next(author_lists(rows, readings, revision))
    assert sources == [0, 1, 3, 4]
    assert "当地采用纸本" not in payload["text"]
    assert [e["segments"][0]["exact"] for e in payload["evidence"]] == [rows[i].text for i in sources]
    assert not list(author_lists(rows, readings[:-1], revision))
    other = {"text":rows[1].text, "social_context":{"attributions":[{"reason":"本文作者"}, {"reason":"调查员"}]}}
    assert not list(author_lists(rows, readings + [(1, other, 5)], revision))
