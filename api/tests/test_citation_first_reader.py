from unittest.mock import patch

import pytest
from catalog.models import EditorialRevision, Topic
from catalog.services.field_assistant.entry_lookup import lookup_entry
from reading.social_ambiguity import readings
from tests.test_external_library import BASE, grant


def test_conflicting_readings_and_clear_controls():
    nested = "韩明教授认为，调查范围需要限定，正如马克思所说，这个判断有其条件。"
    result = readings(nested, "")
    assert any(row["type"] == "nested_report" and set(row["candidates"]) == {"韩明","马克思"} for row in result)
    assert not readings("马克思和韦伯的著作均列在书目中。", "")
    assert not readings("韦伯指出，讨论需要限定范围。", "")
    assert not readings("两个地区的迁移率都降低了。", "")
    assert not readings("“左与右”是分析中的一对概念。", "")
    assert readings("场域在两套研究中都有使用。", "", [("场域", ["理论甲", "理论乙"])])[0]["type"] == "term_sense"


@pytest.mark.django_db
def test_published_editorial_is_distinct_and_withdrawal_invalidates(reader_client):
    topic = Topic.objects.create(name="草稿名称", slug="curated-topic", editorial_status="published", description="不能显示的草稿")
    EditorialRevision.objects.create(target_type="topic", target_id=topic.pk, revision=1, status="published",
        materialized_preview={"name":"馆编主题", "slug":"curated-topic", "description":"已发布的主题解释。"})
    req = {"tool":"editorial","kind":"topic"}
    client = grant(reader_client)
    found = client.get(BASE, {**req, "question":"主题解释"}).data["editorial"]
    assert len(found) == 1 and found[0]["source_kind"] == "library_editorial" and "citation" not in found[0]
    assert client.get(BASE, {**req, "question":"书库如何解释馆编主题？"}).data["editorial"][0]["title"] == "馆编主题"
    assert not client.get(BASE, {**req, "question":"不能显示"}).data["editorial"]
    args = {**req,"entry_id":str(topic.pk),"revision":found[0]["revision"]}
    detail = client.get(BASE,args).data["editorial"][0]
    assert detail["sections"] == [{"section":"主题简介","text":"已发布的主题解释。"}]
    assert client.get(BASE,{**args,"revision":"0"*64}).status_code == 404
    topic.editorial_status = "draft"
    topic.save(update_fields=["editorial_status"])
    assert client.get(BASE,args).status_code == 404


def test_a_title_does_not_start_an_online_search():
    with patch("catalog.services.field_assistant.entry_lookup.read_entry") as fetch:
        result = lookup_entry("douban", "书名有多个版本")
    fetch.assert_not_called()
    assert result["state"] == "choose_entry" and result["results"] == []


def test_redirect_stays_on_selected_record():
    from catalog.services.field_assistant.entry_lookup import same_entry_redirect
    base = "https://baike.baidu.com/item/"
    assert same_entry_redirect("baidu", base+"甲", base+"甲/123")
    assert not same_entry_redirect("baidu", base+"甲/123", base+"甲/456")
    assert not same_entry_redirect("baidu", base+"甲", base+"乙")
    base = "https://book.douban.com/"
    assert same_entry_redirect("douban", base+"isbn/9787100000000", base+"subject/1234/")
    assert not same_entry_redirect("douban", base+"subject/1234", base+"subject/5678")


@pytest.mark.parametrize("method", ["generate", "stream", "generate_json"])
def test_disabled_4b_never_reaches_transport(method):
    from types import SimpleNamespace
    from ingestion.services.ai_client import AIClient, AIConfigurationError
    cfg = SimpleNamespace(model="Qwen3.5-4B-MLX", metadata_model="", enabled=True, max_concurrency=1, reasoning={})
    client = AIClient(config=cfg)
    args = (dict(task="attribution", system_prompt="", document_text="test", schema={}, prompt_version="1")
            if method == "generate_json" else dict(messages=[]))
    with patch.object(client, "_http_client") as http, pytest.raises(AIConfigurationError, match="4B"):
        result = getattr(client, method)(**args)
        if method == "stream":
            list(result)
    http.assert_not_called()


def test_secondary_references_preserve_the_mediator_and_original_authors():
    from reading.social_ambiguity import secondary_citations
    text = "An earlier general claim. A later comparison (Rivera [Lopez] 1974, Smith 1992, both cited in Jones 2017)."
    [note] = secondary_citations(text)
    assert note["original_sources"] == ["Rivera [Lopez]", "Smith"]
    assert note["cited_through"] == "Jones"
    assert text[note["span_start"]:note["span_end"]].startswith("(Rivera")
    assert secondary_citations("(Smith 1992; Jones 2017)") == []
    assert secondary_citations("(the material was cited in Jones 2017)") == []
    assert secondary_citations("(Smith and Lee 1992, cited in Jones 2017)") == []
