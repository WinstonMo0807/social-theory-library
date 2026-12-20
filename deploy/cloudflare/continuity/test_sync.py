"""Control-plane integration. Synthetic accounts, local D1/R2 and no external API."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
from types import SimpleNamespace
from uuid import uuid4

import pytest
import httpx
from django.core.files.base import ContentFile

from catalog.models import Asset, Edition, Page, Work, EditorialRevision
from distribution import edge_budget as budget, edge
from distribution import continuity_storage as store
from distribution.continuity_export import Objects
from distribution.continuity_sync import synchronize, state
from reading.models import Annotation
from reading.services import decrypt_private_text
from tests.conftest import reader_user, admin_user, isolated_default_cache  # noqa: F401
from tests.v304_helpers import activate_catalog_revision


class LocalBucket:
    def __init__(self, send):
        self.blobs, self.send = {}, send

    def put_object(self, Key, Body, Metadata, **kwargs):
        raw = Body if isinstance(Body,bytes) else Body.read()
        assert hashlib.sha256(raw).hexdigest()==Metadata["sha256"]
        assert Key not in self.blobs
        assert self.send(store=Key,data=base64.b64encode(raw).decode(),meta=Metadata)
        tag=hashlib.md5(raw,usedforsecurity=False).hexdigest()
        self.blobs[Key]={"Metadata":Metadata,"ContentLength":len(raw),"ETag":tag}
        return {"ETag":tag}

    def head_object(self,Key,**kwargs):
        return self.blobs[Key]

    def delete_object(self,Key,**kwargs):
        del self.blobs[Key]

    def get_paginator(self,name):
        return self

    def paginate(self,**kwargs):
        yield {"Contents":[{"Key":k,"Size":v["ContentLength"]} for k,v in self.blobs.items()]}

    def list_multipart_uploads(self,**kwargs):
        return {}


def catalogue(folder, title):
    folder.mkdir(exist_ok=True)
    index={}
    for url in ("/render/","/render/home","/render/library","/works.json"):
        data=(f"<html>{title}</html>" if url.startswith("/render/") else "[]").encode()
        key=hashlib.sha256(data).hexdigest()
        (folder/key).write_bytes(data)
        index[url]={"hash":key,"type":"application/json" if url=="/works.json" else "text/html; charset=utf-8"}
    (folder/"inventory.json").write_text(json.dumps(index))
    return folder


@pytest.fixture
def local(tmp_path,settings):
    settings.STL_EDGE_STATE=str(tmp_path)
    settings.MEDIA_ROOT=str(tmp_path/"media")
    settings.R2_BUCKET="isolated"
    budget.save("ready.json",{})
    key=secrets.token_bytes(32)
    p=subprocess.Popen(["node",str(Path(__file__).with_name("sync-local.cjs"))],stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,text=True,env={k:os.environ[k] for k in ("WEB","PATH","NODE_PATH","HOME") if k in os.environ})
    print(json.dumps(base64.b64encode(key).decode()),file=p.stdin,flush=True)
    def send(**packet):
        print(json.dumps(packet),file=p.stdin,flush=True)
        response=p.stdout.readline()
        assert response
        return json.loads(response)
    try:
        yield key,send,LocalBucket(send)
    finally:
        p.stdin.close()
        p.wait(timeout=12)


@pytest.mark.django_db
def test_full_cycle(local,tmp_path,reader_user,admin_user,monkeypatch):
    key,send,bucket=local
    def query(sql,params=()):
        return send(sql=sql,params=params)
    raw=b"%PDF-1.7 synthetic material"
    digest=hashlib.sha256(raw).hexdigest()
    work=Work.objects.create(title="合成材料",document_type="book")
    edition=Edition.objects.create(work=work,state="published",is_primary=True,public_slug=uuid4().hex)
    asset=Asset.objects.create(edition=edition,kind="normalized",status="ready",validation_status="valid",
        sha256=digest,byte_size=len(raw),file=ContentFile(raw,name="synthetic.pdf"),is_current=True,
        access_status="registered",page_count=1)
    page=Page.objects.create(asset=asset,index=1,text="合成原文",width=595,height=842)
    activate_catalog_revision(edition,reader_asset=asset)
    config=dict(actors=[reader_user.pk,admin_user.pk],assets="published",release="build",
        account_id="0"*32,database_id=str(uuid4()),token=secrets.token_hex())
    def tick(healthy=True,sql=query):
        return synchronize(config,key,query=sql,storage=bucket,ready=lambda _:healthy,
            render=lambda c,s:catalogue(tmp_path/"public",work.title))
    def session(user):
        cookie=secrets.token_hex(32)
        query("INSERT INTO sessions(access_hash,actor,generation,expires,renew_until,remember) "
              "VALUES(?,?,?,unixepoch()+600,unixepoch()+600,0)",
              [hashlib.sha256(cookie.encode()).hexdigest(),str(user.pk),user.token_version])
        return dict(actor=str(user.pk),cookie=cookie)
    def check(url,status=200,session=None,**extra):
        result=send(url=url,**(session or dict(actor="",cookie="")),**extra)
        assert result["status"]==status,(url,result["status"],result["text"][:60])
        return result["text"]
    # A staged snapshot must reuse previously uploaded private ciphertext across ticks.
    monkeypatch.setattr(store,"MAX_OBJECTS",1)
    assert tick()["state"]=="copying-objects"
    for _ in range(14):
        result = tick()
        if result["state"]=="prepared":
            break
        assert result["state"]=="copying-objects"
        assert state(query,"build")["mode"]=="stale"
    assert result["grants"]==2
    monkeypatch.setattr(store,"MAX_OBJECTS",256)
    assert tick()["state"]=="current"
    previous = budget.load(store.READERS)[str(asset.pk)]
    del bucket.blobs[budget.OFFLINE_PREFIX+previous["source"]]
    # Trigger a new export without changing page data. A missing cached blob
    # must be recreated before the release becomes eligible for takeover.
    query("UPDATE continuity_state SET valid_until=unixepoch()+10")
    assert tick()["state"]=="missing-reader"
    assert state(query,"build")["mode"]=="stale"
    assert tick()["state"]=="prepared"
    assert budget.load(store.READERS)[str(asset.pk)]==previous
    query("UPDATE continuity_state SET mode='stale',pending=1,revision=revision+1")
    assert tick()["state"]=="origin-writing"
    query("UPDATE continuity_state SET pending=0,revision=revision+1")
    assert tick()["state"]=="prepared"
    initial=len(bucket.blobs)
    work.title="更新后的书目"
    work.save(update_fields=["title","updated_at"])
    assert tick()["state"]=="prepared"
    assert len(bucket.blobs)>initial
    assert sum(k.startswith("reading-v1/") for k in bucket.blobs)==1
    assert "更新后的书目" in check("/home")
    assert state(query,"build")["mode"]=="cloud"
    reader,staff=session(reader_user),session(admin_user)
    pdf=f"/api/distribution/assets/{asset.pk}/file/"
    assert check(pdf,206,reader,range="bytes=0-4")=="%PDF-"
    assert json.loads(check(f"/api/catalog/assets/{asset.pk}/pages/1/",200,reader))["text"]=="合成原文"
    base=f"/api/catalog/admin/library/works/{work.pk}/"
    detail=base+f"?edition={edition.pk}"
    draft=json.loads(check(detail,200,staff))
    check(detail,403,reader)
    check(base+"edits/",200,staff,body={"edition_id":str(edition.pk),"request_id":str(uuid4()),
          "sections":{"work":{"abstract":"云端简介"}},"edit_version":draft["editing"]["edit_version"]})
    def note(text):
        check("/api/reading/annotations/",201,reader,body=dict(asset=str(asset.pk),page=str(page.pk),
              kind="note",quote="合成原文",tags=[],color="yellow",request_id=str(uuid4()),body=text,
              selector=dict(type="TextQuoteSelector",page_index=1,exact="合成原文",bboxes=[])))
    note("断源后")
    assert tick(False)["state"]=="origin-unhealthy" and not Annotation.objects.exists()
    assert tick()["state"]=="checking-recovery"
    assert Annotation.objects.count()==1
    assert EditorialRevision.objects.get(target_id=work.pk,status="draft").patch["abstract"]=="云端简介"
    query("UPDATE continuity_state SET healthy=unixepoch()-120")
    def race(sql,params):
        if sql.startswith("UPDATE continuity_state SET epoch="):
            note("切回前一刻")
        return query(sql,params)
    assert tick(sql=race)["state"]=="changed"
    assert state(query,"build")["mode"]=="cloud"
    assert budget.promised_space()>0
    def lost_reply(sql,params):
        result=query(sql,params)
        if sql.startswith("UPDATE continuity_state SET epoch="):
            raise TimeoutError("simulated restart after D1 committed")
        return result
    with pytest.raises(TimeoutError):
        tick(sql=lost_reply)
    assert state(query,"build")["mode"]=="prepared"
    assert budget.promised_space()>0 and (tmp_path/store.INSTALL).exists()
    installed=state(query,"build")["epoch"]
    assert tick()["state"]=="current"
    assert budget.load(store.INDEX)["epoch"]==installed
    assert not (tmp_path/store.INSTALL).exists() and budget.promised_space()==0
    assert set(decrypt_private_text(a.body_ciphertext) for a in Annotation.objects.all())=={"断源后","切回前一刻"}
    assert query("SELECT count(*) n FROM pending_journal")[0]["n"]==0
    assert tick()["state"]=="current"
    # Lose the source again. Read the new snapshot and ensure the previous journal isn't overlaid twice.
    check("/home")
    check(pdf,403,reader,range="bytes=0-4")
    reader=session(reader_user)
    rows=json.loads(check("/api/reading/annotations/?asset="+str(asset.pk),200,reader))
    assert rows["count"]==2
    assert tick()["state"]=="checking-recovery"
    query("UPDATE continuity_state SET healthy=unixepoch()-120")
    assert tick()["state"]=="returned"
    check("/home")
    reader=session(reader_user)
    def check_cursor(sql,params):
        if sql.startswith("SELECT seq,actor") and not params[0]:
            pytest.fail("lost the cursor")
        return query(sql,params)
    assert tick(sql=check_cursor)["state"]=="checking-recovery"
    query("UPDATE continuity_state SET healthy=unixepoch()-120")
    inventory=bucket.get_paginator
    def revoke(name):
        reader_user.is_active=False
        reader_user.save(update_fields=["is_active"])
        return inventory(name)
    monkeypatch.setattr(bucket,"get_paginator",revoke)
    assert tick()["state"]=="changed"
    assert state(query,"build")["mode"]=="cloud"
    check(pdf,403,reader,range="bytes=0-4")
    check("/api/reading/annotations/",403,reader,body={"asset":str(asset.pk),"request_id":str(uuid4())})
    monkeypatch.setattr(bucket,"get_paginator",inventory)
    assert tick(False)["state"]=="origin-unhealthy"
    check(pdf,403,reader,range="bytes=0-4")
    edition.state="draft"
    edition.save(update_fields=["state"])
    assert tick(False)["state"]=="origin-unhealthy"
    check(pdf,403,session(admin_user),range="bytes=0-4")


def test_shared_pool(tmp_path,settings):
    settings.STL_EDGE_STATE=str(tmp_path)
    settings.STL_CONTINUITY_OTHER_BYTES=0
    gb=10**9
    assert budget.STAGE_BYTES==gb and budget.capacity(0)==9*gb
    assert budget.capacity(2*gb)==7*gb and budget.capacity(3*gb)==6*gb
    assert budget.capacity(2*gb,3*gb)==6*gb
    with pytest.raises(budget.BudgetUnavailable):
        budget.capacity(3*gb+1)
    keys=["a"*64,"b"*64,"c"*64]
    sizes={edge.key(k):gb for k in keys}
    meta=budget.OFFLINE_PREFIX+"d"*64
    hot,protected=budget.partition({**sizes,meta:200},{keys[0]:gb})
    assert sum(protected.values())==gb+200 and sum(hot.values())==2*gb
    weights={str(k):(10-k)*10**8 for k in range(9)}
    copies={k:SimpleNamespace(kind="normalized",byte_size=gb) for k in weights}
    assert len(edge.choose(weights,copies,{},budget.capacity(0)))==9
    assert list(edge.choose(weights,copies,{},budget.capacity(0,3*gb)))==list(map(str,range(6)))
    settings.STL_CONTINUITY_OTHER_BYTES=50_000_000
    assert budget.capacity(0)==8_950_000_000
    with pytest.raises(budget.BudgetUnavailable):
        budget.capacity(2_950_000_001)


@pytest.mark.django_db
def test_storage_only_outage_does_not_block_normal_boot_checks(tmp_path,settings,monkeypatch):
    from django.test import Client
    from distribution import continuity_sync
    client=Client()
    path=tmp_path/"boot.json"
    settings.STL_CONTINUITY_BOOT_REPORT=str(path)
    monkeypatch.setattr(continuity_sync,"_boot_id",lambda:"current")
    def probe():
        reply=client.get("/api/ready/",HTTP_X_STL_STORAGE_PROBE="1")
        assert reply["Cache-Control"]=="no-store"
        assert reply.json()["database"] is True
        assert "boot_id" not in reply.json() and "checks" not in reply.json()
        return reply.status_code
    assert probe()==503
    path.write_text(json.dumps(dict(boot_id="previous",checks={"nas":"ok","mounts":"ok"})))
    assert probe()==503
    path.write_text(json.dumps(dict(boot_id="current",checks={"nas":"TimeoutExpired","mounts":"ok"})))
    assert probe()==503 and client.get("/api/ready/").status_code==200
    path.write_text(json.dumps(dict(boot_id="current",checks={"nas":"ok","mounts":"ok"})))
    assert probe()==200
    os.utime(path,(1,1))
    assert probe()==503
    path.write_bytes(b"{")
    assert probe()==503
    settings.STL_CONTINUITY_BOOT_REPORT=""
    assert client.get("/api/ready/",HTTP_X_STL_STORAGE_PROBE="1").status_code==200


@pytest.mark.django_db
def test_managed_tick_requests_rotation_and_reports_only_counts(tmp_path,settings,monkeypatch):
    from django.db import connection
    from distribution import tasks, continuity_sync
    key=secrets.token_bytes(32)
    path=tmp_path/"private"
    path.write_text(json.dumps(dict(target=str(connection.settings_dict["NAME"]),writer="managed",
        record_key=base64.b64encode(key).decode())))
    path.chmod(0o600)
    settings.STL_CONTINUITY_SYNC_FILE=str(path)
    settings.STL_EDGE_STATE=str(tmp_path)
    settings.STL_EDGE_PDF=True
    called=[]
    def blocked(config,record_key):
        assert record_key==key
        return {"state":"waiting-for-rotation","cursor":9}
    monkeypatch.setattr(continuity_sync,"synchronize",blocked)
    monkeypatch.setattr(tasks,"rotate_private_copies",lambda:called.append(1))
    assert tasks.recover_continuity()["state"]=="waiting-for-rotation"
    assert called==[1]
    report=budget.load("continuity-health.json")
    assert report.pop("checked_at")>0 and report=={"state":"waiting-for-rotation","cursor":9}
    path.chmod(0o644)
    with pytest.raises(RuntimeError):
        tasks.recover_continuity()
    assert called==[1]


@pytest.mark.django_db
def test_managed_worker_from_configuration(local,tmp_path,settings,monkeypatch):
    """Exercise the actual task, HTTP query encoder, boot probe and file cache together."""
    from django.db import connection
    from distribution import tasks, continuity_sync
    from distribution.continuity_export import selection, digest
    from ingestion.services import r2_staging
    key,send,bucket=local
    boot=tmp_path/"latest.json"
    config=dict(target=str(connection.settings_dict["NAME"]),writer="managed",actors=[],assets=[],
        account_id="0"*32,database_id=str(uuid4()),token=secrets.token_hex(),release="build",
        boot_report=str(boot),record_key=base64.b64encode(key).decode())
    private=tmp_path/"worker.json"
    private.touch(mode=0o600)
    private.write_text(json.dumps(config))
    settings.STL_CONTINUITY_SYNC_FILE=str(private)
    settings.STL_EDGE_PDF=True
    monkeypatch.setattr(r2_staging,"r2_client",lambda:bucket)
    monkeypatch.setattr(continuity_sync,"_boot_id",lambda:"current")
    calls=[]
    def http(request):
        if request.url.host=="books.winstonmo.com":
            assert request.url.path=="/api/ready/" and "Authorization" not in request.headers
            return httpx.Response(200,json=dict(service="social-theory-library-api",status="ready",
                                             database=True,pending_migrations=0))
        assert request.url.host=="api.cloudflare.com" and request.method=="POST"
        assert request.url.path=="/client/v4/accounts/{account_id}/d1/database/{database_id}/query".format(**config)
        assert request.headers["authorization"]=="Bearer "+config["token"]
        packet=json.loads(request.content)
        calls.append(packet["sql"].split()[0])
        return httpx.Response(200,json={"success":True,"result":[{"success":True,"results":send(**packet)}]})
    client=httpx.Client
    monkeypatch.setattr(httpx,"Client",lambda **kw:client(**{**kw,"transport":httpx.MockTransport(http)}))
    def run():
        return tasks.recover_continuity.apply(throw=True).get()["state"]
    assert run()=="origin-unhealthy"
    def healthy(value):
        report={k:"ok" for k in ("services","mounts","nas","redis","lan","pdf")}
        report["nas"]=value
        boot.write_text(json.dumps(dict(boot_id="current",tunnels_up=["local"],checks=report)))
    healthy("ok")
    cache=tmp_path/"continuity-builds"
    cache.mkdir()
    day=send(sql="SELECT unixepoch()/86400 AS day",params=[])[0]["day"]
    stamp=digest(["build",selection(config).public,day])
    catalogue(cache/stamp,"托管联调")
    assert run()=="prepared" and run()=="current"
    # Force the scheduled daily refresh with no data change and lose the origin
    # before transfer. The complete old release should still be able to take over.
    send(sql="UPDATE continuity_state SET valid_until=valid_until-86400",params=[])
    original=continuity_sync.Objects.public_files
    def fail_refresh(self,folder):
        assert send(sql="SELECT mode FROM continuity_state",params=[])==[{"mode":"prepared"}]
        raise OSError("local disk temporarily unavailable")
    monkeypatch.setattr(continuity_sync.Objects,"public_files",fail_refresh)
    with pytest.raises(RuntimeError,match="OSError"):
        run()
    assert budget.load("continuity-health.json")["state"]=="failed"
    monkeypatch.setattr(continuity_sync.Objects,"public_files",original)
    assert "托管联调" in send(url="/home",actor="",cookie="")["text"]
    assert run()=="checking-recovery"
    healthy("pending")
    assert run()=="origin-unhealthy"
    healthy("ok")
    assert run()=="checking-recovery"
    send(sql="UPDATE continuity_state SET healthy=unixepoch()-120",params=[])
    assert run()=="returned"
    assert {"SELECT","UPDATE"}==set(calls)
    assert budget.load("continuity-health.json")["state"]=="returned"


@pytest.mark.django_db
def test_rotation_returns_borrowed_room(tmp_path,settings,monkeypatch):
    from ingestion.services import r2_staging
    gb=10**9
    settings.STL_EDGE_STATE=str(tmp_path)
    settings.STL_EDGE_PDF=True
    settings.STL_CONTINUITY_PINS=False
    settings.STL_CONTINUITY_OTHER_BYTES=0
    keys=[f"{i:064x}" for i in range(9)]
    sizes={k:gb for k in keys}
    sizes[keys[0]]=900_000_000
    weights={k:(10-i)*10**8 for i,k in enumerate(keys)}
    copies={k:SimpleNamespace(kind="normalized",byte_size=v) for k,v in sizes.items()}
    meta=budget.OFFLINE_PREFIX+"f"*64
    live={edge.key(k):v for k,v in sizes.items()}
    live[meta]=100_000_000
    stage={}
    bucket=SimpleNamespace(delete_object=lambda Key,**kw:live.pop(Key))
    monkeypatch.setattr(r2_staging,"r2_client",lambda:bucket)
    monkeypatch.setattr(budget,"inventory",lambda client:(dict(live),dict(stage),set()))
    monkeypatch.setattr(edge,"candidates",lambda:(weights,copies))
    budget.save("ready.json",sizes)
    with pytest.raises(budget.BudgetUnavailable):
        edge.reconcile(apply=True)
    budget.save("continuity-protected.json",{keys[0]:sizes[keys[0]]})
    assert edge.reconcile(apply=True)["borrowed_bytes"]==2*gb
    budget.check_staging(gb,bucket)
    with pytest.raises(r2_staging.R2UploadCapacityError):
        budget.check_staging(gb+1,bucket)
    stage["staging/import"]=gb
    batch=Objects(tmp_path)
    fake=tmp_path/"projected"
    with fake.open("wb") as fp:
        fp.truncate(gb)
    batch.files["d"*64]=fake
    assert store.materialize(bucket,batch,"old")=="waiting-for-rotation"
    assert budget.promised_space()==2*gb
    weights.pop(keys[0])
    copies.pop(keys[0])
    result=edge.reconcile(apply=True)
    assert result["stale"]==1 and result["borrowed_bytes"]==gb and result["hot_capacity"]==7*gb
    assert result["offline_bytes"]==gb and stage=={"staging/import":gb}
    assert set(live)=={meta,*(edge.key(k) for k in keys[:-1])}
    assert budget.load("ready.json")=={k:sizes[k] for k in keys[:-1]}
    with fake.open("wb") as fp:
        fp.truncate(2*gb+1)
    with pytest.raises(budget.BudgetUnavailable):
        store.materialize(bucket,batch,"old")
    assert budget.promised_space()==2*gb


def test_gc_requires_confirmed_epoch_and_owner(tmp_path,settings):
    settings.STL_EDGE_STATE=str(tmp_path)
    bucket=LocalBucket(None)
    digest="a"*64
    name=budget.OFFLINE_PREFIX+digest
    bucket.blobs[name]={"Metadata":{"owner":"stl-continuity-v1","sha256":digest}}
    budget.save(store.INDEX,{"epoch":"one","objects":{digest:1}})
    store.collect_retired(bucket,"two")
    store.collect_retired(bucket,"one",exclude={digest})
    assert name in bucket.blobs
    bucket.blobs[name]["Metadata"]["owner"]="other"
    from rest_framework.exceptions import ValidationError
    with pytest.raises(ValidationError):
        store.collect_retired(bucket,"one")
    bucket.blobs[name]["Metadata"]["owner"]="stl-continuity-v1"
    store.collect_retired(bucket,"one")
    assert not bucket.blobs and not budget.load(store.INDEX)["objects"]


@pytest.mark.django_db
@pytest.mark.skipif(not os.getenv("STL_TEST_CATALOG"),reason="requires locally rendered catalogue")
def test_install_original_pages(local):
    key,send,bucket=local
    folder=Path(os.environ["STL_TEST_CATALOG"])
    index=json.loads((folder/"inventory.json").read_bytes())
    config=dict(actors=[], assets=[], release="build",account_id="0"*32,database_id=str(uuid4()),token=secrets.token_hex())
    def query(sql,params=()):
        return send(sql=sql,params=params)
    for _ in range(1+len(index)//store.MAX_OBJECTS):
        result=synchronize(config,key,query=query,storage=bucket,ready=lambda _:True,render=lambda c,s:folder)
        if result["state"]=="prepared":
            break
        assert result["state"]=="copying-objects"
        assert not query("SELECT 1 FROM catalogue LIMIT 1")
    assert result["public"]==len(index) and len(bucket.blobs)==len({v["hash"] for v in index.values()})
    assert query("SELECT count(*) n FROM catalogue")[0]["n"]==len(index)
    for path,entry in index.items():
        if path.startswith("/render/"):
            reply=send(url=path.removeprefix("/render"),actor="",cookie="")
            assert reply["status"]==200 and hashlib.sha256(reply["text"].encode()).hexdigest()==entry["hash"],path
