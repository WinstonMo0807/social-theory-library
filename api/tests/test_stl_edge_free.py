import json
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from catalog import intelligent as ai
from catalog.models import Page
from catalog.services.workspace_edits import workspace_edit_version
from distribution import edge, edge_budget as budget
from ingestion.services import r2_staging
from .test_outline_atlas_20261018 import outline_source
from .test_r2_staging_upload import create_batch, r2_settings
from .v304_helpers import activate_catalog_revision


@pytest.fixture
def guard(tmp_path,settings):
    settings.STL_EDGE_STATE = str(tmp_path)
    settings.STL_EDGE_PDF = True
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "books.winstonmo.com"]
    settings.STL_INTELLIGENT_URL = "https://stl-intelligent.fake.workers.dev/v1/intake"
    settings.STL_INTELLIGENT_SECRET = "mock"*10
    budget.save("ready.json",{})
    budget.save("budget.json",{"schema":1,"day":budget.today(),"usage":{}})
    return tmp_path


def test_protect_quota_threads(guard):
    def use(_):
        try:
            budget.reserve("ai",actor="one")
            return 1
        except budget.BudgetUnavailable:
            return 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(use,range(64)))==40
    for actor in ["b","c","d"]:
        budget.reserve("ai",40,actor=actor)
    assert budget.reserve("ai",actor="e",observe=True)==0
    with pytest.raises(budget.BudgetUnavailable):
        budget.reserve("ai",actor="e")
    with patch.object(budget,"today",return_value=budget.today()+1):
        assert budget.reserve("ai",actor="one",observe=True)==40
    (guard/"budget.json").unlink()
    with pytest.raises(FileNotFoundError):
        budget.reserve("a")


def test_rolling_window(guard):
    day=budget.today()
    assert budget.reserve("a",400000)==0
    with patch.object(budget,"today",return_value=day+31), pytest.raises(budget.BudgetUnavailable):
        budget.reserve("a")
    with patch.object(budget,"today",return_value=day+32):
        assert budget.reserve("a")==399999


def test_dedicated_presign_size(guard,r2_settings):
    item=SimpleNamespace(staging_status="uploading",staging_total_parts=1,staging_file_size=7213,
        staging_part_size=8388608,staging_object_key="staging/mock.pdf",staging_upload_id="sample")
    part=r2_staging.sign_r2_parts(item,[1,1])[0]
    signed=parse_qs(urlsplit(part["url"]).query)["X-Amz-SignedHeaders"][0]
    assert "content-length" in signed and part["size"]==7213 and budget.reserve("a",observe=True)==399992


@pytest.mark.django_db
def test_staging_overflow_and_orphan_deny(guard,admin_user,r2_settings):
    batch=create_batch(admin_user)
    opts=dict(batch_id=batch.pk,user=admin_user,source_filename="test.pdf",file_size=5000,
              client_token="synthetic-token",file_last_modified=0)
    with patch.object(budget,"inventory",return_value=({},{"staging/x":budget.STAGE_BYTES-4999},set())), \
            pytest.raises(r2_staging.R2UploadCapacityError):
        r2_staging.create_r2_upload(**opts)
    with patch.object(budget,"inventory",return_value=({},{},{("unknown","u")})), \
            pytest.raises(r2_staging.R2UploadCapacityError):
        r2_staging.create_r2_upload(**opts)
    assert not batch.items.exists()


def test_selection():
    copies={k:SimpleNamespace(kind=kind,byte_size=size) for k,kind,size in (
        ("a","normalized",20),("b","ocr_pdf",20),("c","normalized",4),("d","normalized",1000))}
    assert list(edge.choose(dict(a=10,b=10,c=2,d=1),copies,{},24))==["b","c"]
    assert list(edge.choose(dict(a=10,b=10,c=2,d=1),copies,{"a":20},24))==["a","c"]


def test_2000_pdfs_fit_free():
    copies={str(n):SimpleNamespace(kind="ocr_pdf", byte_size=27473000) for n in range(2000)}
    ranked={str(n):(n+1)*1_000_000 for n in range(2000)}
    chosen=edge.choose(ranked,copies,{})
    assert len(chosen)==218 and "1999" in chosen and "0" not in chosen
    assert sum(x.byte_size for x in chosen.values()) <= budget.HOT_BYTES
    assert (budget.STAGE_BYTES, budget.HOT_BYTES, budget.OFFLINE_BYTES) == (10**9, 6*10**9, 3*10**9)


@pytest.mark.django_db
def test_edge_same_permissions_and_nas_fallback(guard,outline_source,reader_user,settings):
    asset,doc,path=outline_source
    asset.access_status="registered"
    asset.byte_size=path.stat().st_size
    asset.is_current=True
    asset.save()
    asset.edition.state="published"
    asset.edition.save()
    activate_catalog_revision(asset.edition,reader_asset=asset,document_revision=doc)
    settings.ALLOW_LOCAL_PUBLIC_ASSET_ACCESS=True
    settings.REQUIRE_CLOUD_FOR_PUBLICATION=False
    settings.PUBLIC_DEPLOYMENT_MODE=False
    client=APIClient()
    url=reverse("asset-edge-file",kwargs={"asset_id":asset.pk})
    headers=dict(HTTP_X_STL_EDGE="probe-v1",HTTP_RANGE="bytes=1-9",
                 HTTP_HOST="books.winstonmo.com",HTTP_CF_IPCOUNTRY="HK")
    budget.save("ready.json",{asset.sha256:asset.byte_size})
    assert client.get(url,**headers).status_code in [401,403]
    client.force_authenticate(reader_user)
    for country in ("CN", "XX", "T1", ""):
        assert client.get(url,**{**headers,"HTTP_CF_IPCOUNTRY":country}).status_code==206
    legacy=reverse("asset-file",kwargs={"asset_id":asset.pk})
    assert client.get(legacy,**headers).status_code==206
    result=client.get(url,**headers)
    assert result.status_code==200 and result["X-STL-Ready"]==asset.sha256 and not result.content
    assert "no-store" in result["Cache-Control"]
    assert client.get(url+"?download=original",**headers).status_code==206
    assert client.get(url,HTTP_X_STL_EDGE="probe-v1",HTTP_RANGE="bytes=1-2,4-5").status_code==416
    budget.save("ready.json",{})
    result=client.get(url,**headers)
    assert result.status_code==206 and b"".join(result.streaming_content)==path.read_bytes()[1:10]
    budget.save("ready.json",{asset.sha256:asset.byte_size})
    asset.access_status="restricted"
    asset.save()
    assert client.get(url,**headers).status_code==403
    asset.edition.state="draft"
    asset.edition.save()
    assert client.get(url,**headers).status_code==404


def test_reject_inventions_and_ambiguous_year():
    rows=ai.fragments([(1,"《虚构书目》\n出版时间 2017 年\n版权页 2019 年\n书名：甲\n电话 1234\nISBN 978-0-306-40615-7")])
    fields,notes=ai.local(rows)
    assert "publication_year" not in fields and notes and fields["isbn13"][1]=="9780306406157"
    assert not any("电话" in r["value"] for r in rows)
    assert ai.grounded('{"title":[1,"虚构书目"],"publisher":[1,"捏造出版社"],"publication_year":[2,"2017"]}',rows)=={"title":[0,"虚构书目"]}
    with pytest.raises(ValueError):
        ai.grounded('{"title":[1,"虚构书目"],"title":[2,"虚构书目"]}',rows)
    assert ai.grounded('{"title":[true,"虚构书目"]}',rows)=={}


def test_no_second_generation(guard):
    with patch.object(ai.httpx,"post") as call:
        call.return_value.json.return_value={"text":'{"publisher":[1,"测试出版社"]}'}
        rows=[{"value":"测试出版社","page":1}]
        assert ai.analyze(rows,"a","test")[0]["publisher"]==[0,"测试出版社"]
        ai.analyze(rows,"a","test")
        assert call.call_count==1
        assert json.loads(call.call_args.kwargs["content"])==["测试出版社"]
        assert budget.reserve("ai",actor="a",observe=True)==39


@pytest.mark.django_db
def test_only_current_admin_preview(guard,outline_source,admin_user,reader_user):
    asset,_,_=outline_source
    asset.access_status="registered"
    asset.is_current=True
    asset.save()
    Page.objects.create(asset=asset,index=1,text="《合成测试》\n示范出版社\n出版日期 2020年")
    version=workspace_edit_version(asset.edition)
    url=reverse("stl-intelligent",kwargs={"edition_id":asset.edition_id})
    def call(actor,**opts):
        client=APIClient()
        client.force_authenticate(actor)
        return client.post(url,{"version":version,"action":"preview",**opts},format="json",HTTP_X_EDITOR_OWNER=str(actor.pk))
    with patch.object(ai.httpx,"post") as external:
        assert call(reader_user).status_code==403
        response=call(admin_user)
        assert response.status_code==200 and response.data["lines"]
        assert call(admin_user,version="old").status_code==409
        assert call(admin_user,action="extract",fingerprint="stale",selection=[0]).status_code==409
        external.assert_not_called()


@pytest.mark.django_db
def test_pinned_auto_survives_eviction_and_rejects_replacement(guard, outline_source, reader_user, settings):
    from django.core.files.base import ContentFile
    from catalog.models import Asset
    asset, doc, path = outline_source
    asset.access_status = "registered"
    asset.byte_size = path.stat().st_size
    asset.is_current = True
    asset.save()
    asset.edition.state = "published"
    asset.edition.ocr_status = "succeeded"
    asset.edition.save()
    activate_catalog_revision(asset.edition, reader_asset=asset, document_revision=doc)
    settings.ALLOW_LOCAL_PUBLIC_ASSET_ACCESS = True
    settings.REQUIRE_CLOUD_FOR_PUBLICATION = False
    settings.PUBLIC_DEPLOYMENT_MODE = False
    source = path.read_bytes()
    alternate = source + b"\n%TEST COPY"
    derivative = Asset.objects.create(
        edition=asset.edition, source_asset=asset, kind="ocr_pdf", status="ready",
        is_current=True, validation_status="valid", access_status="inherit",
        page_count=3, byte_size=len(alternate), sha256=sha256(alternate).hexdigest(),
        validation_details={"source_normalized_asset_id":str(asset.pk),
                            "visual_source_sha256":asset.sha256,"geometry_status":"validated"})
    derivative.file.save("alternative.pdf",ContentFile(alternate))
    client = APIClient()
    client.force_authenticate(reader_user)
    access = reverse("asset-access",kwargs={"asset_id":asset.pk})
    original = client.get(access).data["url"]
    assert "reading_copy" not in original
    edge.observe(asset,asset,"",len(source))
    weights,copies=edge.candidates()
    assert copies[derivative.sha256]==derivative
    budget.save("ready.json",{derivative.sha256:len(alternate)})
    assert client.get(access).data["url"] == original
    client.defaults.update(HTTP_HOST="books.winstonmo.com")
    for country in ["CN","XX","T1",""]:
        local = client.get(access,HTTP_CF_IPCOUNTRY=country).data
        assert all("edge-v1" not in local[k] and "reading_copy" not in local[k]
                   for k in ["url", "download_url", "original_download_url"])
    client.defaults.update(HTTP_CF_IPCOUNTRY="HK")
    payload = client.get(access).data
    assert "edge-v1" in payload["download_url"] and "edge-v1" not in payload["original_download_url"]
    assert payload["served_asset_id"] == str(derivative.pk)
    assert payload["requested_asset_id"] == str(asset.pk)
    pinned = payload["url"]
    assert "reading_copy" in pinned
    assert client.get(pinned,HTTP_X_STL_EDGE="probe-v1")["X-STL-Ready"]==derivative.sha256
    budget.save("ready.json",{})
    assert b"".join(client.get(pinned).streaming_content)==alternate
    assert b"".join(client.get(original).streaming_content)==source
    assert b"".join(client.get(payload["original_download_url"]).streaming_content)==source
    assert client.get(pinned+"x").status_code==404
    derivative.is_current=False
    derivative.save()
    assert client.get(pinned).status_code==404
    assert "reading_copy" not in client.get(access).data["url"]


@pytest.mark.django_db
def test_hot_rotation_cannot_remove_staging(guard,outline_source,settings):
    asset,doc,path=outline_source
    asset.byte_size=path.stat().st_size
    asset.access_status="registered"
    asset.is_current=True
    asset.save()
    asset.edition.state="published"
    asset.edition.save()
    activate_catalog_revision(asset.edition,reader_asset=asset,document_revision=doc)
    edge.observe(asset,asset,"",asset.byte_size)
    settings.R2_BUCKET="test"
    stage={"staging/keep.pdf":1024}
    old="b"*64
    budget.save("ready.json",{old:200})
    with patch("ingestion.services.r2_staging.r2_client") as s3, patch.object(edge,"put") as put, \
         patch.object(budget,"inventory",return_value=({edge.key(old):200},stage,set())):
        result=edge.reconcile(apply=True)
        assert result["added"]==1
        assert budget.load("ready.json")=={asset.sha256:asset.byte_size}
        put.assert_called_once()
        s3.return_value.delete_object.assert_called_once_with(Bucket="test",Key=edge.key(old))


def test_ocr_boundary_cases(tmp_path):
    import fitz
    from ingestion.services.extract import extract_native_pages, ocr_required_page_indexes
    text = "Library evaluation example for the embedded page text. " * 4
    with fitz.open() as source:
        p=source.new_page(width=300,height=400)
        p.insert_textbox(p.rect,text,fontsize=11)
        scan=p.get_pixmap().tobytes("png")
    path=tmp_path/"mixed.pdf"
    with fitz.open() as doc:
        p=doc.new_page(width=300,height=400)
        p.insert_textbox(p.rect,text,fontsize=11)
        p=doc.new_page(width=300,height=400)
        p.insert_image(p.rect,stream=scan)
        p=doc.new_page(width=300,height=400)
        for i in range(4):
            p.insert_image(fitz.Rect(0,i*100,300,(i+1)*100),stream=scan,keep_proportion=False)
        p=doc.new_page(width=300,height=400)
        p.insert_image(p.rect,stream=scan)
        p.insert_textbox(p.rect,"X"*60,fontsize=8,render_mode=3)
        p=doc.new_page(width=300,height=400)
        p.insert_textbox(p.rect,text,fontsize=11)
        doc.save(path)
    pages,detected=extract_native_pages(path)
    assert detected
    assert 2 in ocr_required_page_indexes(pages)
    assert not {1,5}.intersection(ocr_required_page_indexes(pages))
    # Characterize v1 blind spots until reviewed recognition thresholds replace v1.
    print("per-page-v1",[(p.index,p.raster_coverage,len(p.text),p.ocr_reasons) for p in pages])


@pytest.mark.django_db(transaction=True)
def test_two_editors_cannot_reserve_same_free_space(guard, admin_user, r2_settings, monkeypatch):
    from django.db import connection, connections
    from threading import Barrier
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL transaction lock")
    monkeypatch.setattr(budget, "STAGE_BYTES", 9_000)
    overlap = Barrier(2)
    batches = [create_batch(admin_user).pk for _ in range(2)]

    def concurrent_list(_client):
        overlap.wait(timeout=5)
        return {}, {}, set()

    def reserve_one(i):
        try:
            item, _ = r2_staging.create_r2_upload(batch_id=batches[i], user=admin_user,
                source_filename="example.pdf", file_size=5000, file_last_modified=0,
                client_token=f"test-concurrent-{i}")
            return r2_staging.serialize_staging_session(item)["sign_part_batch_size"]
        except r2_staging.R2UploadCapacityError:
            return 0
        finally:
            connections.close_all()

    with patch.object(budget, "inventory", side_effect=concurrent_list), patch.object(r2_staging, "r2_client") as fake:
        fake.return_value.create_multipart_upload.return_value = {"UploadId": "mock"}
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(reserve_one, [0, 1])) == [0, 12]


def test_inventory_checks_both_listings_and_refuses_truncation(guard, r2_settings):
    from unittest.mock import MagicMock
    client = MagicMock()
    client.get_paginator.return_value.paginate.return_value = [
        {"Contents":[{"Key":"staging/test", "Size":123}]},
        {"Contents":[{"Key":edge.key("f"*64), "Size":456}]},
    ]
    client.list_multipart_uploads.return_value = {"Uploads":[{"Key":"staging/x", "UploadId":"test"}]}
    hot, stage, pending = budget.inventory(client)
    assert (sum(hot.values()), sum(stage.values()), len(pending)) == (456, 123, 1)
    client.list_multipart_uploads.return_value = {"IsTruncated":True}
    with pytest.raises(budget.BudgetUnavailable):
        budget.inventory(client)


def test_dates_and_numbers_do_not_use_model_tokens():
    rows = [{"value":s} for s in ("ISBN 978-0-306-40615-7","出版日期：2021年","丛书 2022年","某出版社 2021年")]
    assert ai.model_rows(rows,[0,1,2,3])==[2,3]
    assert ai.model_rows(rows,[0,1])==[]


def test_legacy_heat_and_new_files_aggregate_and_manifest_refreshes(guard):
    day=budget.today()
    budget.save(f"heat-{day}.json", {"one":[1,10]})
    budget.save(f"heat-{day}-a.json", {"one":[2,20]})
    budget.save(f"heat-{day-14}-f.json", {"old":[99,999]})
    assert edge.scores()=={"one":3*65536+30}
    assert edge.ready_sizes()=={}
    budget.save("ready.json", {"a":1})
    assert edge.ready_sizes()=={"a":1}
    budget.save("ready.json", {"b":2})
    assert edge.ready_sizes()=={"b":2}


def test_transport_reuse_never_crosses_process_or_config(guard, r2_settings):
    with patch.object(r2_staging.os, "getpid", return_value=100):
        first = r2_staging.r2_client()
        assert r2_staging.r2_client() is first
    with patch.object(r2_staging.os, "getpid", return_value=101):
        second = r2_staging.r2_client()
        assert first is not second
        r2_settings.R2_BUCKET = "different-test-bucket"
        assert r2_staging.r2_client() is not second
    r2_staging._pooled_client.cache_clear()
