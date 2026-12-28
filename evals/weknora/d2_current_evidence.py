"""Read-only D2 snapshots -> anonymous pipe -> disposable, transaction-only SQLite.

Only citation bindings, never model prose or a claimed approval, are used to
construct test relations. No production write connection in the child.
"""
from collections import Counter
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import json
import os
import subprocess
import sys
import traceback


HERE = Path(__file__).resolve()
API = HERE.parents[2] / "api"
VERSION = "current-evidence-1"


def require(ok):
    if not ok:
        raise ValueError("incomplete_replay")


def snapshot(item, statuses, reader, live, manifest, check):
    from catalog import models as m
    from catalog.services.knowledge_sources import locator, digest
    import chapter_thread_desk as ui

    rev = m.DocumentRevision.objects.select_related("asset__edition").get(pk=item["rev"])
    asset = rev.asset
    require(str(asset.pk) == item["asset"] and str(asset.edition_id) == item["edition"]
            and asset.access_status in statuses and str(asset.edition.work_id) == item["work"])
    anchors = rev.anchors.filter(validation="verified_text").order_by("pk")
    sample = anchors.filter(segments__order__gt=0).first() or anchors.first()
    original = locator(sample, reader)
    require(original["document_revision_id"] == item["rev"])
    proofs, used, bindings = {}, set(), []

    def remember(segments, checksum):
        coords = [[s["page_number"], s["start"], s["end"], s["content_hash"]] for s in segments]
        used.update(row[0] for row in coords)
        tag = digest([item["rev"], coords, checksum])
        proofs[tag] = [coords, checksum]
        return tag

    first = remember(original["segments"], original["content_hash"])
    ed = item["edition"]
    if ed in live[2]["books"]:
        book = ui.authorized_volume(item, statuses, check)
        records, _ = ui.ui.rebuild(book, manifest[ed], live, check)
        for record in records:
            for entry in record["entries"]:
                unit = entry["unit"]
                require(not unit["publication_eligible"] and not unit["retrieval_eligible"])
                refs = []
                for pick in entry["selected"]:
                    check()
                    proof = pick["ref"]
                    tag = remember(proof["segments"], digest(book.verify(proof)))
                    refs.append([tag, pick["role"]])
                require(refs)
                bindings.append([unit["id"], refs])

    pages = list(rev.page_snapshots.filter(page_number__in=used).order_by("page_number").values(
        "id", "page_number", "text", "printed_label", "text_source", "content_hash"))
    require(len(pages) == len(used) and all(digest(p["text"]) == p["content_hash"] for p in pages))
    return dict(ids={k:item[k] for k in ("work", "edition", "asset", "rev")},
                file=asset.sha256, checksum=rev.text_checksum, number=rev.revision, count=asset.page_count,
                access=asset.access_status, pages=pages, sample=first, anchor=str(sample.pk),
                proofs=proofs, bindings=bindings)


def fixture(data, stats, *, shared=False):
    from django.db import connection, transaction
    from catalog import models as m
    from catalog.services import knowledge_workspace as ws, knowledge_compilation as jobs
    from catalog.services.knowledge_public import page_data
    from catalog.services.knowledge_sources import create_anchor, locator, digest
    from catalog.services.retrieval.knowledge_graph import _complete_parts
    from catalog.services.semantic_search import viewer_access_statuses
    from ingestion.services.publication import _withdraw_edition
    require(connection.vendor == "sqlite" and connection.settings_dict["NAME"] == ":memory:"
            and connection.in_atomic_block)
    reader = SimpleNamespace(is_authenticated=True, is_active=True)
    access = viewer_access_statuses(authenticated=True)
    ids = data["ids"]
    from uuid import UUID
    work, _ = m.Work.objects.get_or_create(pk=UUID(ids["work"]),
        defaults=dict(title="隔离验证", document_type="book"))
    ed = m.Edition.objects.create(pk=ids["edition"], work=work, state="published")
    asset = m.Asset.objects.create(pk=ids["asset"], edition=ed, file="in-memory/fixture.pdf",
        kind="normalized", status="ready", validation_status="valid", access_status=data["access"],
        page_count=data["count"], sha256=data["file"])
    rev = m.DocumentRevision.objects.create(pk=ids["rev"], asset=asset, revision=data["number"],
        source_checksum=data["file"], text_checksum=data["checksum"])
    rev.refresh_from_db()
    ed.active_catalog_revision = m.CatalogPublicationRevision.objects.create(edition=ed,
        revision=1, status="active", fulltext_ready=True, metadata_ready=True, reader_asset=asset,
        document_revision=rev, snapshot={}, content_fingerprint=digest(ids))
    ed.save(update_fields=["active_catalog_revision"])
    for row in data["pages"]:
        m.RevisionPage.objects.create(document_revision=rev, **row)
    anchors = {}
    for tag, (parts, checksum) in data["proofs"].items():
        a = create_anchor(rev, [dict(page_number=n,start=i,end=j) for n,i,j,_ in parts])
        restored = locator(a, reader)
        require(restored["content_hash"] == checksum and
                [[s["page_number"],s["start"],s["end"],s["content_hash"]] for s in restored["segments"]] == parts)
        anchors[tag] = a
        stats["cross_page"] += int(len({s[0] for s in parts}) > 1)
        stats["segments"] += len(parts)
    stats["pages"] += len(data["pages"])
    stats["verified_ranges"] += len(anchors)
    stats["editions"] += 1

    def block(kind=None, obj=None):
        refs = [{"type":kind, "id":str(obj.pk)}] if kind else []
        return dict(id=str(uuid4()), type="analysis", text="仅供依赖测试", references=refs)

    def page(blocks):
        obj = m.KnowledgePage.objects.create(slug=str(uuid4()), status="published", title="测试用关系",
                                             body_blocks=blocks)
        ws.sync_dependencies(obj)
        return obj

    # The placeholders carry the same links and roles. They are never the drafts.
    blocks = [block("anchor", anchors[data["sample"]])]
    for unit, links in data["bindings"]:
        claim = m.Assertion.objects.create(text="模拟已发布关系", status="published",
                                            origin={"fixture":True, "binding_hash":digest(unit)})
        m.AssertionSource.objects.create(assertion=claim, edition=ed, work=work, document_revision=rev)
        for tag, role in links:
            require(role in {"supports","qualifies","opposes","illustrates","context"})
            m.AssertionEvidence.objects.create(assertion=claim, anchor=anchors[tag],
                stance="context" if role=="illustrates" else role, note=role)
            stats["role_"+role] += 1
        blocks.append(block("assertion", claim))
    stats["drafts"] += len(blocks)-1
    refs = list(a.pk for a in anchors.values())
    for start in range(0,len(refs),8):
        require(_complete_parts(refs[start:start+8], access))
    if shared:
        return ed, rev, blocks
    source = page(blocks)
    middle = page([block("knowledge_page",source)])
    top = page([block("knowledge_page",middle),block()])
    expected = [v.body_blocks for v in (source,middle,top)]
    require(page_data(source, reader)["blocks"] == blocks and page_data(top, reader)["blocks"] == expected[2])
    require(jobs.wiki_context(source, blocks) == (blocks, []))
    before = m.KnowledgeBlockDependency.objects.filter(stale=True)
    require(not before.exists())
    _withdraw_edition(ed, reason="isolated_replay_only")
    require(not page_data(source, reader)["blocks"] and not page_data(middle, reader)["blocks"]
            and page_data(top, reader)["blocks"] == expected[2][-1:])
    require(not jobs.wiki_context(source, blocks)[0]
            and jobs.wiki_context(top, expected[2])[0] == expected[2][-1:])
    for start in range(0,len(refs),8):
        require(_complete_parts(refs[start:start+8], access) is None)
    stale = set(before.values_list("block_id",flat=True))
    for i, obj in enumerate((source,middle,top)):
        obj.refresh_from_db()
        require(obj.body_blocks == expected[i])
    require({str(pk) for pk in stale} == {b["id"] for b in [*blocks, *expected[1], expected[2][0]]})
    _withdraw_edition(ed, reason="repeat")
    require(stale == set(before.values_list("block_id",flat=True)))
    stats["invalidated_blocks"] += len(stale)
    stats["unchanged_independent"] += 1
    stats["unchanged_original_blocks"] += len(stale)+1
    transaction.set_rollback(True)

def replay(shared=False):
    import django
    django.setup()
    from django.db import connection, connections, transaction
    from django.core.management import call_command
    require(list(connections) == ["default"] and connection.vendor == "sqlite"
            and connection.settings_dict["NAME"] == ":memory:")
    with connection.cursor() as cursor:
        cursor.execute("PRAGMA temp_store=MEMORY")
    inputs = json.load(sys.stdin)
    call_command("migrate",interactive=False,verbosity=0,stdout=sys.stderr)
    stats = Counter()
    if shared:
        from d2_edition_dependencies import joint
        with transaction.atomic():
            joint(inputs, stats, fixture, require)
    else:
        for item in inputs:
            with transaction.atomic():
                fixture(item, stats)
    print(json.dumps(dict(stats),sort_keys=True),flush=True)


def isolated(items, check, *, shared=False):
    check()
    env = dict(PATH=os.environ["PATH"], PYTHONPATH=str(API), PYTHONDONTWRITEBYTECODE="1",
               DATABASE_URL="sqlite:///:memory:", DJANGO_SETTINGS_MODULE="config.settings",
               CACHE_URL="", CELERY_BROKER_URL="memory://", OMP_NUM_THREADS="1",
               OPENBLAS_NUM_THREADS="1", VECLIB_MAXIMUM_THREADS="1")
    raw = json.dumps(items, ensure_ascii=False, default=str).encode()
    with subprocess.Popen([sys.executable, str(HERE), "--joint-memory" if shared else "--memory"], env=env, cwd=API,
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
        # Keep a single uninterrupted pipe write. Retrying communicate(None)
        # after a timeout can strand the child with only a partial JSON input.
        from concurrent.futures import ThreadPoolExecutor, wait
        with ThreadPoolExecutor(max_workers=1) as pipe:
            pending = pipe.submit(proc.communicate, raw)
            try:
                while not wait([pending], timeout=0.5).done:
                    check()
                out, err = pending.result()
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait()
    if proc.returncode:
        for line in err.splitlines():
            if line.startswith(b"replay-error "):
                print(line.decode()[:360])
        raise ValueError("replay_stopped")
    check()
    return json.loads(out)


def audit(check, store, *, shared=False):
    from django.contrib.auth import get_user_model
    from django.db import connection
    from d2_work import shelf, SHA
    from d2_unseen import key
    from catalog.services import knowledge_public, knowledge_compilation, knowledge_workspace
    from catalog.services.retrieval import locators, knowledge_graph
    from ingestion.services import publication
    import chapter_thread_desk as ui
    with connection.cursor() as cursor:
        cursor.execute("show transaction_read_only")
        require(cursor.fetchone()[0]=="on")
    items, statuses, scope = shelf(check)
    head, inputs = ui.current()
    require(inputs)
    _, live, _ = inputs
    manifest = ui.read("discourse-1/chapter-catalog.json",ui.MANIFEST)["editions"]
    users = get_user_model().objects.filter(is_active=True)
    reader = users.get(username="stl-test-reader")
    admin = users.get(username="stl-test-admin")
    def fresh():
        scope()
        access, books = ui.allowed(ui.current_operator(admin), manifest, [v["edition"] for v in items])
        require(all(item["access"] in access and all(item[k] == value for k,value in books[item["edition"]].items())
                    for item in items))
        require(ui.last(ui.LOG)==head and users.filter(pk=reader.pk).exists())
    fresh()
    snapshots = []
    for i,item in enumerate(items,1):
        check()
        snapshots.append(snapshot(item,statuses,reader,live,manifest,check))
        if i%10==0 or i==len(items):
            print("sampled",i,flush=True)
            fresh()
    # The chapter view counts only grouped material. Check all four pilot
    # books against the complete preview, including non-grouped draft links.
    drafts = [row for s in snapshots for row in s["bindings"]]
    require(len(drafts) == live[2]["counts"]["proposals"] == len({row[0] for row in drafts}))
    roles = Counter("role_"+role for _, links in drafts for _,role in links)
    print("preview", len(drafts), "grouped", head["counts"]["drafts"], flush=True)
    # Reuse the same input selection for the independent and shared-catalogue controls.
    stats = isolated(snapshots,check,shared=shared)
    fresh()
    require(stats["editions"] == 58 and stats["drafts"] == len(drafts)
            and all(stats[k] == v for k,v in roles.items()))
    if shared:
        require(stats["rollbacks"] == 58 and stats["expected_invalidations"] == 4*len(items)+len(drafts)+4)
    else:
        require(stats["invalidated_blocks"] == 3*len(items)+len(drafts))
    files = [HERE, *[Path(m.__file__) for m in (knowledge_public, knowledge_compilation,
             knowledge_workspace, locators, knowledge_graph, publication)],
             API/"catalog/services/intelligence.py", API/"catalog/services/knowledge_compilation_plan.py"]
    files.extend(API/"catalog/services"/name for name in ("knowledge_core.py", "intelligence_remote.py"))
    if shared:
        files.append(HERE.with_name("d2_edition_dependencies.py"))
    protocol = "joint-editions-1" if shared else VERSION
    report = dict(protocol=protocol,shelf=SHA,preview=head["checkpoint"],mode="synthetic_withdrawal_sqlite",
        code={p.name:sha256(p.read_bytes()).hexdigest() for p in files},counts=stats,
        samples=key([[s["ids"],s["anchor"],s["sample"],s["bindings"]] for s in snapshots]))
    stamp = key(report)
    store.put(stamp,report)
    store.event(protocol,stamp,"isolated_replay",counts=stats)
    print(stamp, stats, flush=True)


if __name__ == "__main__":
    if sys.argv[1:] in (["--memory"],["--joint-memory"]):
        try:
            replay(shared=sys.argv[1]=="--joint-memory")
        except Exception as exc:
            frames=[(Path(frame.filename).name,frame.lineno) for frame in traceback.extract_tb(exc.__traceback__)]
            print("replay-error",type(exc).__name__,frames[-7:],file=sys.stderr)
            sys.exit(1)
    else:
        from d2_discourse_plan import guarded,safe
        if sys.argv[1:]==["--joint"]:
            safe(lambda:guarded("joint-editions-1",lambda check,store:audit(check,store,shared=True)))
        elif not sys.argv[1:]:
            safe(lambda:guarded(VERSION,audit))
        else:
            raise SystemExit("expected --joint or no arguments")
