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
def local(tmp_path,settings,request):
    settings.STL_EDGE_STATE=str(tmp_path)
    settings.MEDIA_ROOT=str(tmp_path/"media")
    settings.R2_BUCKET="isolated"
    budget.save("ready.json",{})
    key=secrets.token_bytes(32)
    p=subprocess.Popen(["node",str(Path(__file__).with_name("sync-local.cjs"))],stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,text=True,env={**{k:os.environ[k] for k in ("WEB","PATH","NODE_PATH","HOME","STL_TEST_CATALOG") if k in os.environ},
            "STL_BROWSER":str(int(request.node.name=="test_password_browser"))})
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

@pytest.mark.django_db
@pytest.mark.parametrize("algorithm",["argon2","pbkdf2_sha256"])
def test_existing_reader_login(local,tmp_path,reader_user,admin_user,algorithm):
    from django.contrib.auth.hashers import make_password
    key,send,bucket=local
    reader_user.username="synthetic-reader"
    password=" 阅读 "+secrets.token_hex(12)
    reader_user.password=make_password(password,hasher=algorithm)
    reader_user.save()
    ids=[reader_user.pk,admin_user.pk]
    config=dict(actors=ids,password_actors=ids,assets=[],release="build",
        record_key=base64.b64encode(key).decode(),login_key=base64.b64encode(key[::-1]).decode(),
        account_id="0"*32,database_id=str(uuid4()),token=secrets.token_hex())
    def query(sql,params=()):
        return send(sql=sql,params=params)
    def tick():
        return synchronize(config,key,query=query,storage=bucket,ready=lambda _:True,
            render=lambda c,s:catalogue(tmp_path/"public","登录"))["state"]
    assert tick()=="prepared"
    assert tick()=="current"
    assert query("SELECT count(*) n FROM reader_logins")==[{"n":2}]
    assert send(url="/home")["status"]==200
    assert send(login=reader_user.email,password=password.strip())["status"]==401
    assert send(login=admin_user.email,password=password)["status"]==401
    for name in (reader_user.email.upper(),reader_user.username):
        session=send(login=name,password=password)
        assert session["status"]==200 and session["replay"]==401
        assert session["actor"]==str(reader_user.pk)
        assert send(url="/api/auth/me/",cookie=session["cookie"])["status"]==200
    assert send(url="/api/auth/token/refresh/",body={},cookies=session["refresh"])["status"]==200
    assert send(url="/api/auth/token/refresh/",body={},cookies=session["refresh"])["status"]==401
    reader_user.set_password(secrets.token_hex())
    reader_user.save()
    assert tick()=="checking-recovery"
    assert not query("SELECT 1 FROM active_sessions")
    assert send(login=reader_user.username,password=password)["status"]==401
    query("UPDATE login_limits SET attempts=8")
    assert send(login=reader_user.username,password=password)["status"]==429


@pytest.fixture
def managed(local,tmp_path,reader_user,admin_user):
    """Two different original roles, one private test file, simulated disconnection."""
    from ingestion.models import FieldLock
    key,send,bucket=local
    admin_user.role="editor"
    admin_user.save()
    def query(sql,params=()):
        return send(sql=sql,params=params)
    raw=b"%PDF-1.7 synthetic managed"
    work=Work.objects.create(title="原书",document_type="book")
    edition=Edition.objects.create(work=work,state="published",is_primary=True,public_slug=uuid4().hex)
    asset=Asset.objects.create(edition=edition,kind="normalized",status="ready",validation_status="valid",
        sha256=hashlib.sha256(raw).hexdigest(),byte_size=len(raw),file=ContentFile(raw,name="two.pdf"),is_current=True,
        access_status="registered",page_count=2)
    pages=[Page.objects.create(asset=asset,index=n,text="合成原文",width=595,height=842) for n in [1,2]]
    activate_catalog_revision(edition,reader_asset=asset)
    FieldLock.objects.create(edition=edition,field_name="subtitle",locked_by=admin_user,locked_value=work.subtitle)
    password=secrets.token_urlsafe()
    reader_user.set_password(password)
    reader_user.save()
    config=dict(actors=[reader_user.pk,admin_user.pk],assets="published",release="build",password_actors=[reader_user.pk],
        record_key=base64.b64encode(key).decode(),login_key=base64.b64encode(key[::-1]).decode(),
        account_id="0"*32,database_id=str(uuid4()),token=secrets.token_hex())
    def render(c,s):
        return catalogue(tmp_path/"public",work.title)
    def tick(build=render,healthy=True):
        return synchronize(config,key,query=query,storage=bucket,ready=lambda _:healthy,render=build)["state"]
    def login():
        r=send(login=reader_user.email,password=password)
        assert r["status"]==200
        return {"actor":r["actor"],"cookie":r["cookie"]}
    def editor():
        cookie=secrets.token_hex(32)
        query("INSERT INTO sessions(access_hash,actor,generation,expires,renew_until,remember) "
              "VALUES(?,?,?,unixepoch()+600,unixepoch()+600,0)",
              [hashlib.sha256(cookie.encode()).hexdigest(),str(admin_user.pk),admin_user.token_version])
        return dict(actor=str(admin_user.pk),cookie=cookie)
    def api(session,path,code=200,**kw):
        result=send(url="/api/"+path,**session,**kw)
        assert result["status"]==code,(path,result["status"],result["text"][:60])
        if code<300 and code!=204:
            return json.loads(result["text"])
    def recover():
        assert tick()=="checking-recovery"
        query("UPDATE continuity_state SET healthy=unixepoch()-120")
        assert tick()=="returned"
    return SimpleNamespace(**locals())


@pytest.mark.django_db
def test_reader_operations(managed):
    from reading.models import Bookmark, SavedItem, ReadingProgress, ReadingHistory
    from reading.notebook import annotation_retired
    m=managed
    aid,work,page=map(str,(m.asset.pk,m.work.pk,m.pages[0].pk))
    assert m.tick()=="prepared"
    assert m.send(url="/home")["status"]==200
    account=m.login()
    def read(name,code=200,**kw):
        return m.api(account,"reading/"+name,code,**kw)
    def add(name,**body):
        return read(name+"/",201,body=body)
    def patch(name,item,**body):
        return read(name+"/"+item["id"]+"/",method="PATCH",body=body)
    def remove(name,item):
        read(name+"/"+item["id"]+"/",204,method="DELETE")
    saved=add("saved",work=work)
    assert add("saved",work=work)["id"]==saved["id"]
    assert read("saved/?work_ids="+work)["count"]==1
    for page_index in (1,2):
        add("progress",asset=aid,current_page=page_index,progress_ratio=page_index/2,last_position={"page":page_index})
        add("history",asset=aid,page_index=page_index,session_seconds=1)
    assert read("history/")["results"][0]["session_seconds"]==2
    assert read("saved/?work="+work)["results"][0]["reading_progress"]["current_page"]==2
    read("progress/",400,body={"asset":aid,"current_page":3})
    mark=add("bookmarks",asset=aid,page=page,label="初")
    assert patch("bookmarks",mark,label="改")["label"]=="改"
    payload=dict(asset=aid,page=page,kind="note",quote="合成原文",tags=[],color="yellow",request_id=str(uuid4()),body="记",
        selector=dict(type="TextQuoteSelector",page_index=1,exact="合成原文",bboxes=[]))
    note=add("annotations",**payload)
    assert add("annotations",**payload)["id"]==note["id"]
    read("annotations/",409,body={**payload,"body":"不同内容"})
    assert patch("annotations",note,body="新",tags=["标签"])["body_text"]=="新"
    assert read("annotations/note-groups/")["results"][0]["note_count"]==1
    for kind in ("highlight","underline"):
        item=add("annotations",**{**payload,"kind":kind,"request_id":str(uuid4())})
        remove("annotations",item)
        read("annotations/"+item["id"]+"/",404)
        read("annotations/",409,body={**payload,"kind":kind,"request_id":item["id"]})
    assert m.api(m.editor(),"reading/annotations/")["count"]==0
    m.api({**account,"actor":str(m.admin_user.pk)},"reading/bookmarks/",403)
    assert not Annotation.objects.exists()
    m.recover()
    assert annotation_retired(m.reader_user,item["id"])
    assert Annotation.objects.count()==1 and decrypt_private_text(Annotation.objects.get().body_ciphertext)=="新"
    assert ReadingProgress.objects.get().current_page==2 and ReadingHistory.objects.get().session_seconds==2
    assert Bookmark.objects.get().label=="改" and SavedItem.objects.count()==1
    assert m.send(url="/home")["status"]==200
    account=m.login()
    assert read("annotations/?asset="+aid)["results"][0]["tags"]==["标签"]
    assert read("progress/")["results"][0]["current_page"]==2
    for name,row in (("saved",saved),("annotations",note),("bookmarks",mark)):
        remove(name,row)
        assert read(name+"/")["count"]==0
    m.recover()
    assert not any(model.objects.exists() for model in (Bookmark,Annotation,SavedItem))
    assert ReadingProgress.objects.get().current_page==2


@pytest.mark.django_db
def test_draft_conflict_does_not_block_readers_or_authorize_return(managed):
    from ingestion.models import AuditEvent
    from reading.models import Bookmark, SavedItem
    m=managed
    assert m.tick()=="prepared"
    original=m.work.updated_at
    m.work.title="馆内已改"
    m.work.save(update_fields=["title","updated_at"])
    m.send(url="/home")
    editor,reader=m.editor(),m.login()
    path=f"catalog/admin/library/works/{m.work.pk}/"
    version=m.api(editor,path+"?edition="+str(m.edition.pk))["editing"]["edit_version"]
    m.api(editor,path+"edits/",body={"edition_id":str(m.edition.pk),"request_id":str(uuid4()),
          "edit_version":version,"sections":{"work":{"title":"离线草稿"}}})
    m.api(reader,"reading/saved/",201,body={"work":str(m.work.pk)})
    assert m.tick()=="draft-conflict"
    assert SavedItem.objects.filter(user=m.reader_user,work=m.work).count()==1
    m.api(reader,"reading/bookmarks/",201,body={"asset":str(m.asset.pk),"page":str(m.pages[0].pk),"label":"保留"})
    assert m.tick()=="draft-conflict"
    assert m.tick()=="draft-conflict"
    assert not AuditEvent.objects.filter(action="continuity.cursor").exists()
    assert not EditorialRevision.objects.filter(target_id=m.work.pk,status="draft").exists()
    assert Work.objects.get(pk=m.work.pk).title=="馆内已改"
    assert Bookmark.objects.get(user=m.reader_user).label=="保留"
    assert m.query("SELECT mode,covered,healthy FROM continuity_state")==[{"mode":"cloud","covered":0,"healthy":0}]
    # Restore the exact fixture baseline to simulate removing the conflict.
    Work.objects.filter(pk=m.work.pk).update(title="原书",updated_at=original)
    m.recover()
    assert EditorialRevision.objects.get(target_id=m.work.pk,status="draft").patch["title"]=="离线草稿"
    assert Bookmark.objects.filter(user=m.reader_user).count()==SavedItem.objects.filter(user=m.reader_user).count()==1
    assert not m.query("SELECT 1 FROM pending_journal LIMIT 1")


@pytest.mark.django_db
def test_editor_and_locks(managed):
    m=managed
    assert m.tick()=="prepared"
    m.send(url="/home")
    editor=m.editor()
    base=f"catalog/admin/library/works/{m.work.pk}/"
    edition=str(m.edition.pk)
    def detail():
        return m.api(editor,base+"?edition="+edition)
    def edit(version,code=200,**sections):
        return m.api(editor,base+"edits/",code,body={"edition_id":edition,"request_id":str(uuid4()),
                      "sections":sections,"edit_version":version})
    m.api(m.login(),base+"?edition="+edition,403)
    m.api(m.login(),"catalog/admin/library/works/",403)
    assert m.api(editor,"catalog/admin/library/works/?q=原书")["results"][0]["id"]==edition
    assert m.api(editor,"catalog/admin/library/works/?q=不存在")["count"]==0
    version=detail()["editing"]["edit_version"]
    edit(version,403,work={"subtitle":"锁定"})
    edit(version,400,work={"is_featured":True})
    edit(version,400,bibliography={"publication_year":799})
    new=edit(version,work={"title":"拟改题名","abstract":"拟改简介"})
    edit(version,409,work={"title":"冲突"})
    edit(new["editing"]["edit_version"],bibliography={"publication_year":2020,"publication_place":"上海","publisher":"合成出版社"})
    current=detail()
    assert current["data"]["work"]["title"]=="拟改题名" and current["data"]["bibliography"]["publication_year"]==2020
    m.recover()
    patch=EditorialRevision.objects.get(target_id=m.work.pk,status="draft").patch
    assert patch["title"]=="拟改题名" and patch["bibliography"]["values"]["publisher"]=="合成出版社"
    m.work.refresh_from_db()
    assert m.work.title=="原书"
    m.send(url="/home")
    editor=m.editor()
    version=detail()["editing"]["edit_version"]
    m.admin_user.role="reader"
    m.admin_user.save()
    assert m.tick(healthy=False)=="origin-unhealthy"
    edit(version,403,work={"title":"降权后"})
    m.recover()
    m.send(url="/home")
    m.api(m.editor(),base+"?edition="+edition,403)


@pytest.mark.django_db
def test_power_loss_during_update(managed,monkeypatch):
    m=managed
    assert m.tick()=="prepared"
    old=state(m.query,"build")["epoch"]
    m.work.title="更新"
    m.work.save(update_fields=["title","updated_at"])
    def disconnect(c,s):
        assert state(m.query,"build")["mode"]=="refreshing"
        assert "原书" in m.send(url="/home")["text"]
        return m.render(c,s)
    assert m.tick(disconnect)=="changed"
    assert state(m.query,"build")["epoch"]==old
    m.api(m.login(),"reading/bookmarks/",201,body={"asset":str(m.asset.pk),"page":str(m.pages[0].pk),"label":"断电中"})
    assert m.tick(healthy=False)=="origin-unhealthy"
    m.recover()
    assert state(m.query,"build")["epoch"]!=old
    assert "更新" in m.send(url="/home")["text"]
    assert m.api(m.login(),"reading/bookmarks/")["results"][0]["label"]=="断电中"


@pytest.mark.django_db
def test_password_browser(managed):
    m=managed
    # When testing a release, require actual HTML and navigation without Web SSR.
    folder = os.environ.get("STL_TEST_CATALOG")
    def render(config, stamp):
        return Path(folder) if folder else m.render(config, stamp)
    count = len(json.loads((Path(folder)/"inventory.json").read_bytes())) if folder else 0
    for _ in range(2+count//store.MAX_OBJECTS):
        status=m.tick(render)
        if status=="prepared":
            break
        assert status=="copying-objects"
    assert status=="prepared"
    m.send(url="/home")
    account=m.login()
    m.api(account,"reading/annotations/",201,body=dict(asset=str(m.asset.pk),page=str(m.pages[0].pk),
          kind="note",quote="合成原文",tags=[],color="yellow",request_id=str(uuid4()),body="浏览器原笔记",
          selector=dict(type="TextQuoteSelector",page_index=1,exact="合成原文",bboxes=[])))
    result=m.send(browser={"email":m.reader_user.email,"password":m.password,"editor":m.editor()["cookie"]})
    assert result=={"ok":True}
    m.recover()
    assert decrypt_private_text(Annotation.objects.get().body_ciphertext)=="浏览器修订"
    assert EditorialRevision.objects.get(target_id=m.work.pk,status="draft").patch["title"]=="浏览器修改题名"


@pytest.mark.django_db
def test_reader_retention_and_conflict(managed):
    from reading.privacy import update_preferences
    from reading.models import Bookmark
    from rest_framework.exceptions import ValidationError
    m=managed
    mark=Bookmark.objects.create(user=m.reader_user,asset=m.asset,page=m.pages[1],label="同步前")
    assert m.tick()=="prepared"
    m.send(url="/home")
    user=m.login()
    path="reading/notebook/bookmarks/"+str(mark.pk)+"/"
    original=m.api(user,path)
    assert original["label"]=="同步前"
    data={"expected_version":original["revision"],"label":"离线改名"}
    assert m.api(user,path,method="PATCH",body=data)["label"]=="离线改名"
    m.api(user,path,409,method="PATCH",body={**data,"label":"旧页面提交"})
    mark.label="在本机修改"
    mark.save()
    with pytest.raises(ValidationError):
        m.tick()
    assert state(m.query,"build")["mode"]=="cloud"
    assert m.query("SELECT count(*) n FROM pending_journal")==[{"n":1}]
    assert Bookmark.objects.get().label=="在本机修改"
    update_preferences(m.reader_user,{"expected_revision":1,"retention":{"personal_notes":False}})
    assert m.tick(healthy=False)=="origin-unhealthy"
    m.api(user,path,403)


@pytest.mark.django_db
def test_history_opt_out(managed):
    from reading.privacy import update_preferences
    m=managed
    update_preferences(m.reader_user,{"expected_revision":1,"retention":{"reading_history":False,"personal_notes":False}})
    assert m.tick()=="prepared"
    m.send(url="/home")
    user=m.login()
    data={"asset":str(m.asset.pk),"page_index":1,"session_seconds":0}
    assert m.api(user,"reading/history/",body=data)["recorded"] is False
    m.api(user,"reading/bookmarks/",403,body={"asset":str(m.asset.pk),"page":str(m.pages[1].pk)})
    assert not m.query("SELECT 1 FROM pending_journal")
    assert m.api(user,"reading/progress/",201,body={"asset":str(m.asset.pk),"current_page":1,
          "last_position":{"page":1},"progress_ratio":0.5})["current_page"]==1
    m.recover()


@pytest.mark.django_db
def test_power_loss_during_object_copy(managed,monkeypatch):
    from reading.models import Bookmark
    m=managed
    assert m.tick()=="prepared"
    initial=state(m.query,"build")
    Bookmark.objects.create(user=m.reader_user,asset=m.asset,page=m.pages[1],label="新书签")
    old_put=m.bucket.put_object
    def lose_power(**kwargs):
        old_put(**kwargs)
        raise OSError("simulated loss of power during upload")
    monkeypatch.setattr(m.bucket,"put_object",lose_power)
    with pytest.raises(OSError):
        m.tick()
    monkeypatch.setattr(m.bucket,"put_object",old_put)
    assert state(m.query,"build")["mode"]=="refreshing"
    m.send(url="/home")
    assert state(m.query,"build")["epoch"]==initial["epoch"]
    assert m.api(m.login(),"reading/bookmarks/")["count"]==0
    m.recover()
    m.send(url="/home")
    assert m.api(m.login(),"reading/bookmarks/")["results"][0]["label"]=="新书签"

def test_managed_oauth_scope_and_private_profile(tmp_path,monkeypatch):
    from distribution.continuity import managed_d1_token
    from rest_framework.exceptions import ValidationError
    home=tmp_path/"authorization"
    home.mkdir(mode=0o700)
    profile=home/".config/.wrangler/config/default.toml"
    profile.parent.mkdir(parents=True)
    profile.touch(mode=0o600)
    cfg=dict(wrangler_home=str(home),node="/private/node",wrangler_cli="/private/wrangler.js")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN","not-a-fallback")
    calls=[]
    def invoke(command,**opts):
        assert "CLOUDFLARE_API_TOKEN" not in opts["env"] and opts["cwd"]==home
        assert command[-3:]==["auth","token","--json"]
        calls.append(True)
        return SimpleNamespace(returncode=0,stdout=b'{"type":"oauth","token":"fixture"}')
    monkeypatch.setattr(subprocess,"run",invoke)
    profile.write_text('scopes=["offline_access","d1:write","workers:write"]')
    with pytest.raises(ValidationError):
        managed_d1_token(cfg)
    profile.write_text('scopes=["d1:write","offline_access"]')
    assert managed_d1_token(cfg)=="fixture"
    with pytest.raises(ValidationError):
        managed_d1_token(dict(cfg,token="alternate"))
    profile.chmod(0o644)
    with pytest.raises(ValidationError):
        managed_d1_token(cfg)
    assert len(calls)==1


def test_offline_card_omits_duplicate_details():
    from distribution.continuity_snapshot import shelf_card
    card=shelf_card({"title":"书目","abstract":"长简介", "edition":{"id":"edition",
        "readable_asset":None, "contributors":[{"role":"author","person":{"preferred_name":"作者","aliases":["别名"]}}]},
        "topics":[{"name":"甲"},{"name":"乙"}]})
    assert card["title"]=="书目" and "abstract" not in card
    assert card["edition"]["readable_asset"] is None and len(card["topics"])==1
    author=card["edition"]["contributors"][0]["person"]
    assert author["preferred_name"]=="作者" and "aliases" not in author
