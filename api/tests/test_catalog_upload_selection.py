from uuid import uuid4

import pytest

from catalog.models import CatalogingSession
from catalog.services.cataloging_sessions import open_cataloging_session
from ingestion.catalog_uploads import settle_assignment
from ingestion.models import CatalogUploadSlot, UploadBatch, UploadItem


@pytest.mark.django_db
@pytest.mark.parametrize(("in_flight", "opened"), [(True, False), (False, False), (False, True)])
def test_file_selection_reuses_manual_process(api_client, admin_user, reader_user, monkeypatch, in_flight, opened):
    session, _ = open_cataloging_session(actor=admin_user, source_type="manual", title="测试书目")
    batch = UploadBatch.objects.create(created_by=admin_user, source="stl4-upload", expected_count=1)
    token = str(uuid4())
    if in_flight:
        CatalogUploadSlot.objects.create(batch=batch, token=token, filename="原件.pdf")
    def received():
        return UploadItem.objects.create(batch=batch, source_filename="原件.pdf", processing_token=token,
                                         file="fixture.pdf", sha256="a"*64, byte_size=100, status="needs_review", dispatch_status="completed")
    item = None if in_flight else received()
    if opened:
        source, _ = open_cataloging_session(actor=admin_user, upload_item_id=item.pk)
    dispatched = []
    monkeypatch.setattr("ingestion.services.dispatch.schedule_upload_item", dispatched.append)
    url = f"/api/ingestion/catalog-files/{session.edition_id}/"
    api_client.force_authenticate(reader_user)
    assert api_client.get(url, HTTP_X_EDITOR_OWNER=str(reader_user.pk)).status_code == 403
    api_client.force_authenticate(admin_user)
    api_client.credentials(HTTP_X_EDITOR_OWNER=str(admin_user.pk))
    assert api_client.get(url).data["options"][0]["filename"] == "原件.pdf"
    data = {"batch": str(batch.pk), "token": token}
    assert api_client.post(url, data, format="json").status_code == 200
    if in_flight:
        item = received()
        settle_assignment(item.pk)
    assert api_client.post(url, data, format="json").status_code == 200
    item.refresh_from_db(); session.refresh_from_db()
    assert item.edition_id == session.edition_id and session.upload_item_id == item.pk
    assert item.preflight_summary["intake_identity"]["mode"] == "use_edition"
    assert dispatched == [str(item.pk)] and CatalogingSession.objects.exclude(status="abandoned").count() == 1
    if opened:
        source.refresh_from_db()
        assert source.status == "abandoned"
    assert api_client.get(url).data["selected"]["status"] == "已关联"


@pytest.mark.django_db
def test_reserved_name_and_account_are_checked(api_client, admin_user, reader_user):
    session, _ = open_cataloging_session(actor=admin_user, source_type="manual", title="核对归属")
    batch = UploadBatch.objects.create(created_by=admin_user, source="stl4-upload", expected_count=1)
    token = str(uuid4())
    slot = CatalogUploadSlot.objects.create(batch=batch, token=token, filename="原件.pdf",
                                            selected_by=admin_user, edition=session.edition)
    item = UploadItem.objects.create(batch=batch, source_filename="其他.pdf", processing_token=token,
                                     file="fixture.pdf", status="needs_review", dispatch_status="completed")
    settle_assignment(item.pk)
    slot.refresh_from_db()
    item.refresh_from_db()
    assert "文件名" in slot.message and item.edition_id is None
    api_client.force_authenticate(admin_user)
    assert api_client.get("/api/ingestion/catalog-files/options/",
                          HTTP_X_EDITOR_OWNER=str(reader_user.pk)).status_code == 403
