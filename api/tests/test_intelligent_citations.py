"""Editorial citation integration, isolated project and synthetic pages only."""
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.urls import reverse
from catalog.models import EvidenceSpan, Edition, Work
from catalog.services import editorial_issues
from catalog.services.intelligent_citations import locate
from .test_intelligent_review import book, guard, outline_source, ai
from .test_issue_workbench_20261022 import new_issue
from .v304_helpers import activate_catalog_revision

pytestmark = pytest.mark.django_db
TITLE = "集市里的熟人"
QUOTE = "到了集日，来往的人才在桥头碰面"


@pytest.fixture
def article(book, admin_user):
    asset, client, _, _ = book
    page = asset.pages.get(index=1)
    page.text = "一位受访者说，" + QUOTE + "。这只是他对雨季的回忆。"
    page.save()
    doc = asset.document_revisions.get()
    start = page.text.index(QUOTE)
    span = EvidenceSpan.objects.create(page=page, document_revision=doc, page_number=1, start_offset=start,
        end_offset=start+len(QUOTE), original_text=QUOTE, content_hash="3"*64)
    asset.access_status = "registered"
    asset.save()
    edition = asset.edition
    edition.work.title = TITLE
    edition.work.save()
    edition.state = "published"
    edition.save()
    activate_catalog_revision(edition, reader_asset=asset, document_revision=doc)
    issue = new_issue(admin_user)
    version = editorial_issues.edit_version("recommendation_issue", issue.pk)
    def request(**kw):
        body = dict(action="citations", object={"kind":"issue","id":str(issue.pk)}, version=version,
                    citations=[{"title":TITLE, "quote":QUOTE}])
        return client.post(reverse("stl-intelligent-review"), {**body,**kw}, format="json",
                           HTTP_X_EDITOR_OWNER=str(admin_user.pk))
    return request, issue, span, asset, version


def test_verified_span_to_real_draft(article, admin_user):
    send, issue, span, asset, version = article
    with patch.object(ai.httpx, "post", side_effect=AssertionError) as model:
        first=send()
        assert first.status_code==200, first.data
        item = first.data["results"][0]
        assert item["state"]=="found", item
        assert "受访者" in item["source"]["before"] and "雨季" in item["source"]["after"]
        assert item["source"]["page_start"] == 1 and item["source"]["text"] == QUOTE
        assert item["target"] == {"type":"span","id":str(span.pk),"document_revision_id":str(span.document_revision_id)}
        assert send(fingerprint=first.data["fingerprint"]).data == first.data
        assert editorial_issues.edit_version("recommendation_issue", issue.pk)==version
        draft=editorial_issues.issue_draft_payload(issue)
        text=f"《{TITLE}》记录了“{QUOTE}”。"
        block={**draft["body_blocks"][0],"type":"analysis","style":"paragraph","text":text,
               "text_marks":[{"kind":"strong","start":1,"end":3}],"references":[item["target"]]}
        editorial_issues.save_issue(issue.pk, {**draft,"edit_version":version,"body_blocks":[block]},admin_user)
        saved=editorial_issues.issue_draft_payload(issue)["body_blocks"][0]
        assert saved["text"]==text and saved["references"]==[item["target"]] and saved["text_marks"]==block["text_marks"]
        assert send(fingerprint=first.data["fingerprint"]).status_code==409
        model.assert_not_called()


def test_refuse_invalid_requests_and_changed_sources(article):
    send, issue, span, asset, _ = article
    first=send().data
    for kw in ({"cloud":True},{"online":True},{"command":"替我发布"},{"citations":[]},
               {"citations":[dict(title=TITLE,quote=QUOTE)]*9}):
        assert send(**kw).status_code==400
    assert send(object={"kind":"issue","id":str(uuid4())}).status_code==404
    assert send(version="old").status_code==409
    span.is_stale=True
    span.save()
    assert send(fingerprint=first["fingerprint"]).status_code==409
    assert send().data["results"]==[{"state":"unlocated"}]
    span.is_stale=False
    span.save()
    asset.access_status="private"
    asset.save()
    assert send().data["results"]==[{"state":"unlocated"}]


def test_ambiguity_and_unpublished_titles(article):
    send, issue, span, asset, _=article
    Work.objects.filter(pk=asset.edition.work_id).update(title="私下改名")
    pairs=[("私下改名",QUOTE),(TITLE,""),(TITLE,"短句"),(TITLE,QUOTE+"啊"),(TITLE,QUOTE)]
    items=send(citations=[dict(title=t,quote=q) for t,q in pairs]).data["results"]
    assert [i["state"] for i in items]==["missing","title_only","fragment","unlocated","found"]
    assert locate(TITLE,QUOTE,[asset.edition,asset.edition])=={"state":"editions"}
    assert "私下改名" not in str(items)


def test_named_path_uses_only_activated_editions(article,book):
    _,_,_,asset,_=article
    _,_,post,_=book
    args=dict(edition=None,action="guide",section="reading_path",task="reading")
    instruction=f"对读《{TITLE}》和《雨季的渡口》"
    r=post(**args,instruction=instruction)
    assert r.status_code==200 and not r.data["ready"]
    assert "没有匹配的公开版本" in "".join(r.data["notes"])
    b=Edition.objects.create(work=Work.objects.create(title="雨季的渡口",document_type="book"),state="published")
    activate_catalog_revision(b,fulltext_ready=False)
    r=post(**args,instruction=instruction)
    assert r.status_code==200 and r.data["ready"],r.data
    assert [i["text"] for i in r.data["rows"] if i["role"]=="candidate" and i["allowed"]]==[TITLE,"雨季的渡口"]
    local=post(**args,instruction="只在馆内"+instruction)
    assert not any(i["allowed"] for i in local.data["rows"])
    assert not post(**args,instruction=f"对读《{TITLE}》和《{TITLE}》").data["ready"]


def test_citations_are_restricted_to_editors(article, book, reader_user):
    _, issue, _, _, version = article
    _, client, _, _ = book
    client.force_authenticate(reader_user)
    response = client.post(reverse("stl-intelligent-review"), {
        "action": "citations", "object": {"kind": "issue", "id": str(issue.pk)},
        "version": version, "citations": [{"title": TITLE, "quote": QUOTE}],
    }, format="json", HTTP_X_EDITOR_OWNER=str(reader_user.pk))
    assert response.status_code == 403
