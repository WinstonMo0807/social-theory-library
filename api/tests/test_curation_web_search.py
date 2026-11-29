import pytest
from unittest.mock import patch, Mock

from catalog.services.field_enrichment.types import SearchResult
from catalog.services.field_enrichment.web import WebSearchError
from tests.test_resilient_publication_v260 import create_item_with_files


@pytest.mark.django_db
def test_web_comparison_is_editor_only_and_sends_only_the_chosen_query(api_client, reader_user, admin_user, settings, tmp_path):
    _, edition, _, _ = create_item_with_files(settings, tmp_path, title="检索测试文献")
    path = "/api/catalog/admin/curation/web-search/"
    body = {"edition_id": str(edition.pk), "query": "核对版本", "abstract": "当前草稿内容"}
    with patch("catalog.services.field_enrichment.web.configured_web_search_adapter") as adapter:
        api_client.force_authenticate(reader_user)
        assert api_client.post(path, body, format="json").status_code == 403
        adapter.assert_not_called()
        api_client.force_authenticate(admin_user)
        adapter.return_value.search.return_value = ([SearchResult(url="https://example.org/book", title="版本说明", snippet="<jats:p>甲与乙 &amp; 原文</jats:p>")], Mock(pk=42))
        result = api_client.post(path, body, format="json", HTTP_X_EDITOR_OWNER=str(admin_user.pk))
        assert result.status_code == 200 and result.data["edition_id"] == str(edition.pk)
        assert result.data["owner_id"] == str(admin_user.pk) and result.data["source_record_id"] == "42"
        assert result.data["results"][0]["snippet"] == "甲与乙 & 原文"
        adapter.return_value.search.assert_called_once_with("核对版本", limit=6)
        adapter.return_value.search.side_effect = WebSearchError("provider_unavailable", "来源不可用")
        result = api_client.post(path, body, format="json", HTTP_X_EDITOR_OWNER=str(admin_user.pk))
        assert result.status_code == 503 and result.data["results"] == []


@pytest.mark.django_db
def test_curated_department_filters_source_and_searches_only_on_request(api_client, admin_user):
    api_client.force_authenticate(admin_user)
    with patch("catalog.services.field_enrichment.web.configured_web_search_adapter") as adapter:
        adapter.return_value.search.return_value = ([SearchResult(url=url, title="词条", snippet="片段") for url in (
            "https://sociology.pku.edu.cn/people/test/", "https://example.org/other/")], None)
        res = api_client.post("/api/catalog/admin/curation/web-search/",
                              {"query":"Pragmatism","source":"pku_sociology"}, format="json")
        assert res.status_code == 200
        assert [row["url"] for row in res.data["results"]] == ["https://sociology.pku.edu.cn/people/test/"]
        adapter.return_value.search.assert_called_once_with("site:sociology.pku.edu.cn Pragmatism", limit=6)


@pytest.mark.django_db
def test_douban_retains_only_metadata_and_reuses_the_selected_entry(api_client, admin_user):
    from catalog.services.field_assistant.entry_lookup import EntryFields
    from ingestion.models import SourceRecord
    page = EntryFields()
    page.feed('<meta property="og:title" content="测试书"><meta property="og:type" content="book">'
              '<meta property="book:isbn" content="9787020002207"><div id="info"><span>出版社:</span>测试社<br>'
              '<span>出版年:</span>2020<br></div><div id="reviews">不应保存的评论</div>')
    api_client.force_authenticate(admin_user)
    url = "https://book.douban.com/subject/1007305/"
    with patch("catalog.services.field_assistant.entry_lookup.read_entry", return_value=(url, page)) as read:
        for _ in range(2):
            res = api_client.post("/api/catalog/admin/curation/web-search/",{"query":"9787020002207","source":"douban"},format="json")
            assert res.data["results"][0]["fields"]["publisher"] == "测试社"
        read.assert_called_once()
    assert "不应保存的评论" not in str(SourceRecord.objects.get(pk=res.data["source_record_id"]).raw_response)


@pytest.mark.django_db
def test_baike_unavailable_is_not_an_empty_success_and_input_is_one_term(api_client, admin_user):
    from ingestion.models import SourceRecord
    api_client.force_authenticate(admin_user)
    url = "/api/catalog/admin/curation/web-search/"
    with patch("catalog.services.field_assistant.entry_lookup.read_entry", side_effect=ValueError) as read:
        res = api_client.post(url, {"source":"baidu","query":"费孝通"},format="json")
        assert res.data["state"] == "source_unavailable" and res.data["results"] == []
        assert res.data["entry_url"].startswith("https://baike.baidu.com/item/")
        assert api_client.post(url,{"source":"baidu","query":"https://example.org/item/abc"},format="json").status_code==400
        read.assert_called_once()
    assert not SourceRecord.objects.filter(provider="curation:baidu").exists()
