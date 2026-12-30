"""Exercise the book tool through the same Django services as the MCP gateway."""
import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest
from catalog import models as m
from ingestion.models import AuditEvent, FieldLock


@pytest.fixture
def library(admin_user, monkeypatch):
    directory = Path(__file__).resolve().parents[2] / "tools" / "stl_mcp"
    monkeypatch.syspath_prepend(str(directory))
    spec = importlib.util.spec_from_file_location("book_domain", directory / "domain.py")
    domain = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(domain)
    work = m.Work.objects.create(title="合成作品", abstract="原正式简介")
    edition = m.Edition.objects.create(work=work, publication_mode="bibliographic", is_primary=True)
    domain.CONFIG = {"actor_id": admin_user.pk, "token_version": admin_user.token_version,
                     "required_sections": ["summary"], "allowed_work_ids": [str(work.pk)]}
    return domain, work, edition


def test_bibliographic_work_all_pages_are_read_only(library, admin_user):
    from django.core.serializers.json import DjangoJSONEncoder
    from curation_pages import PAGE_CATALOG
    domain, work, edition = library
    args = {"work_id": str(work.pk)}
    before = (AuditEvent.objects.count(), m.EditorialRevision.objects.count(), work.updated_at)
    dashboard = domain.ACTIONS["book_workspace"](args, domain.actor())
    assert dashboard["required_sections"] == ["summary"]
    assert dashboard["edition_id"] == str(edition.pk)
    assert not dashboard["has_readable_pdf"] and dashboard["source_revision_count"] == 0
    assert set(PAGE_CATALOG) == {page["key"] for page in dashboard["pages"]}
    for page in dashboard["pages"]:
        result = domain.book_workspace({**args, "page": page["key"]}, admin_user)
        assert result["total"] == page["count"]
        assert result["page"]["key"] == page["key"]
        DjangoJSONEncoder().encode(domain.redact_sources(result))
        if page["mode"] in ("admin_only", "read_only", "upload"):
            assert "draft" not in result
    work.refresh_from_db()
    assert before == (AuditEvent.objects.count(), m.EditorialRevision.objects.count(), work.updated_at)


def test_navigate_locks_and_scopes(library, admin_user, reader_user):
    domain, work, edition = library
    other = m.Work.objects.create(title="另一部作品")
    different = m.Edition.objects.create(work=other, publication_mode="bibliographic")
    alternate = m.Edition.objects.create(work=work, publication_mode="bibliographic", is_primary=False)
    other_person = m.Person.objects.create(preferred_name="另一版译者")
    m.Contribution.objects.create(edition=alternate, person=other_person, role="translator")
    args = {"work_id": str(work.pk)}
    view = lambda **kw: domain.book_workspace({**args, **kw}, admin_user)
    FieldLock.objects.create(edition=edition, field_name="abstract", locked_by=admin_user, locked_value=work.abstract)
    FieldLock.objects.create(edition=edition, field_name="isbn13", locked_by=admin_user, locked_value="123")
    summary = view(page="summary")
    assert summary["current"]["data"]["abstract"] == work.abstract
    assert not summary["draft"]["candidate_fields"] and "operation_base" not in summary["draft"]
    bib = view(page="bibliography")
    assert bib["edition_id"] == str(edition.pk)
    assert "isbn13" in bib["locked"]
    assert bib["draft"]["locked_fields"].get("isbn") == ["isbn13"], bib["draft"]
    versions = view(page="versions", limit=1)
    assert versions["next_offset"] == 1 and versions["total"] == 2
    change = view(page="versions", offset=1)["targets"][0]["focus"]
    assert change["edition_id"] == str(alternate.pk)
    selected = domain.book_workspace(change, admin_user)
    assert selected["draft"]["operation_base"]["target_id"] == str(alternate.pk)
    assert "isbn13" not in selected["locked"]
    assert view(page="scholars")["total"] == 0
    assert view(page="scholars", edition_id=str(alternate.pk))["targets"][0]["id"] == str(other_person.pk)
    with pytest.raises(PermissionError):
        domain.book_workspace(args, reader_user)
    with pytest.raises(PermissionError):
        view(work_id=str(other.pk))
    with pytest.raises(ValueError, match="版本"):
        view(edition_id=str(different.pk))
    with pytest.raises(PermissionError):
        view(page="edition", target_type="edition", target_id=str(alternate.pk))
    for bad in ({"page": "any"}, {"limit": 31}, {"page": "work", "target_id": str(work.pk)},
                {"page": "evidence", "target_type": "evidence_curation", "target_id": str(work.pk)}):
        with pytest.raises(ValueError):
            view(**bad)


def test_navigate_topic_scholar_node_and_evidence(library, admin_user):
    domain, work, edition = library
    person = m.Person.objects.create(preferred_name="合成学者")
    m.Contribution.objects.create(edition=edition, person=person, role="author")
    scholar = m.ScholarProfile.objects.create(person=person, slug="synthetic")
    topic = m.Topic.objects.create(name="合成主题", slug="synthetic")
    m.WorkTopicRelation.objects.create(work=work, topic=topic)
    for kind in ["concept", "theory_tradition"]:
        node = m.KnowledgeNode.objects.create(node_type=kind, canonical_name_zh=kind, slug=kind)
        m.WorkNodeRelation.objects.create(work=work, node=node)
    for key, count in [("topic", 1), ("scholars", 1), ("knowledge_node", 2),
                       ("concept", 1), ("theory", 1), ("evidence", 4)]:
        result = domain.book_workspace({"work_id": str(work.pk), "page": key}, admin_user)
        assert result["total"] == count
        for item in result["targets"]:
            current = domain.book_workspace(item["focus"], admin_user)
            operation = current["draft"]["operation_base"]
            assert operation["target_id"] == item["id"]
            assert operation["expected_version"] == domain.version_for(operation)
            if key == "evidence":
                assert operation["target_type"] == item["kind"]
            if key in ("topic", "scholars", "concept"):
                tab = next(r for r in current["page"]["sections"] if r["key"] == "evidence")
                assert tab["focus"]["target_id"] == item["id"]
                assert domain.book_workspace(tab["focus"], admin_user)["selected"]["kind"] == tab["focus"]["kind"]
                assert "{" not in current["page"]["route"]
            if key == "scholars":
                assert current["selected"] == {"type": "scholar_profile", "id": str(scholar.pk)}
    with pytest.raises(PermissionError):
        domain.book_workspace({"work_id": str(work.pk), "page": "topic",
                               "target_type": "topic", "target_id": str(uuid4())}, admin_user)


def test_prepare_and_resume_including_edition_patch(library, admin_user):
    domain, work, edition = library
    args = {"work_id": str(work.pk), "page": "bibliography"}
    view = domain.book_workspace(args, admin_user)
    op = {**view["draft"]["operation_base"], "key": "book", "request_id": str(uuid4()),
          "note": "出版社书目 https://example.org/catalogue",
          "data": {"bibliography": {"edition_id": str(edition.pk), "values": {"publisher": "合成出版机构"}}}}
    prepared = domain.prepare({"operations": [op]}, admin_user)
    assert prepared["ok"], prepared
    saved = domain.save({"operations": [op]}, admin_user)
    assert saved["ok"], saved
    preview = domain.book_workspace(args, admin_user)
    assert preview["current"]["data"]["bibliography"]["publisher"] == "合成出版机构"
    assert preview["work_edit_version"] != view["work_edit_version"]
    assert "example.org/catalogue" in m.EditorialRevision.objects.get(target_id=work.pk).change_note
    edition.refresh_from_db()
    assert edition.publisher != "合成出版机构"


def test_edition_specific_candidates_and_other_editor(library, admin_user, reader_user, monkeypatch):
    from catalog.services.editorial_revision import create_editorial_revision
    from catalog.services.claims import curation
    domain, work, edition = library
    args = {"work_id": str(work.pk), "edition_id": str(edition.pk)}
    seen = []
    monkeypatch.setattr(curation, "high_value_claim_candidates",
                        lambda work, **kw: seen.append(kw.get("edition_id")) or [])
    domain.book_workspace({**args, "page": "claims"}, admin_user)
    assert seen[-1] == edition.pk
    create_editorial_revision(target_type="work", target_id=work.pk, patch={"abstract": "其他编辑者的稿件"},
                              actor=reader_user, idempotency_key=str(uuid4()))
    view = domain.book_workspace({**args, "page": "summary"}, admin_user)
    assert view["draft"]["blocked_by"] and "operation_base" not in view["draft"]
    assert view["current"]["data"]["abstract"] == "其他编辑者的稿件"
