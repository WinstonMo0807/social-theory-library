"""Real subscription and immutable page fixtures. No model and no experiment manifests."""
import json

import pytest

from catalog.services import knowledge_compilation
from catalog.services.academic_reading import digest
from catalog.services.research import compilation_intake as intake
from tests.test_academic_reading import guard, volume
from tests.test_continuous_reading import answer
from tests.test_weknora_standard import book


def test_reuse_only_same_task_plan_and_model(monkeypatch):
    from unittest.mock import Mock
    slot = intake.QueueSlot()
    prepare = Mock(wraps=intake.reading_queue.prepare)
    monkeypatch.setattr(intake.reading_queue, "prepare", prepare)
    text = "访谈对象回忆时已经搬家。"
    def open_book(owner="run", model="local-model", page=text, rev="rev"):
        return intake.prepare(volume(page, "", "时间有待核实。", rev=rev),
                              model, guard, slot=slot, owner=owner)
    work = open_book()
    expected = digest(work.queue)
    assert slot.entry and text not in json.dumps(json.loads(slot.entry[1]), ensure_ascii=False)
    assert b"local-model" not in slot.entry[1]
    work.queue["runs"].clear()
    assert digest(open_book().queue) == expected and prepare.call_count == 1
    tag, data = slot.entry
    slot.entry = tag, data[:-1]
    assert digest(open_book().queue) == expected and prepare.call_count == 2
    open_book(owner="other")
    open_book(owner="other", model="changed")
    open_book(owner="other", model="changed", page="修订。")
    open_book(owner="other", model="changed", page="修订。", rev="next")
    assert prepare.call_count == 6
    monkeypatch.setattr(intake.os, "getpid", lambda: -1)
    open_book(owner="other", model="changed", page="修订。", rev="next")
    assert prepare.call_count == 7
    slot.limit = 64
    assert digest(open_book().queue) == expected and slot.entry is None
    with pytest.raises(ValueError, match="missing_queue_owner"):
        open_book(owner="")


@pytest.fixture
def scheduled(book, admin_user, settings):
    settings.MAC_INTELLIGENCE_ENABLED = True
    _, _, docs, _, _ = book
    doc = docs[0].document_revision
    knowledge_compilation.configure(doc, admin_user, scope={"mode":"whole"})
    sub = intake.KnowledgeCompilation.objects.get()
    return sub, sub.latest_run


def test_task_plan_without_model_or_experiment(scheduled):
    sub, run = scheduled
    receipt = intake.subscription_plan(run.pk, run.version, guard)
    assert receipt["state"] == "planned" and receipt["counts"]["lines"] == 2
    assert receipt["request"] == sub.requested_hash and not run.artifacts.exists()
    assert receipt == intake.subscription_plan(run.pk, run.version, guard)
    assert "同一正式修订" not in json.dumps(receipt, ensure_ascii=False)
    with pytest.raises(ValueError, match="inactive"):
        intake.subscription_plan(run.pk, run.version+1, guard)


@pytest.mark.parametrize("stop", ["pages", "disabled", "private", "pending", "canceled", "agent"])
def test_reject_before_page_loading(scheduled, stop, monkeypatch):
    sub, run = scheduled
    if stop == "private":
        asset = run.document_revision.asset
        asset.access_status = "private"
        asset.save(update_fields=["access_status"])
    elif stop == "canceled":
        run.status = "canceled"
        run.save(update_fields=["status"])
    else:
        if stop == "pages":
            sub.scope = dict(mode="pages", start=1, end=1)
        if stop == "disabled":
            sub.enabled = False
        if stop == "pending":
            sub.pending_refresh = True
        if stop == "agent":
            sub.execution_mode = "agent"
        sub.save()
    monkeypatch.setattr(intake, "authorized_volume", lambda *a: pytest.fail("page access"))
    with pytest.raises(ValueError, match="inactive|wrong_subscription|withdrawn"):
        intake.subscription_plan(run.pk, run.version, guard)


def test_revocation_during_planning(scheduled, monkeypatch):
    sub, run = scheduled
    original = intake.prepare
    def revoke(*args):
        result = original(*args)
        sub.enabled = False
        sub.save(update_fields=["enabled"])
        return result
    monkeypatch.setattr(intake, "prepare", revoke)
    with pytest.raises(ValueError, match="inactive"):
        intake.subscription_plan(run.pk, run.version, guard)


def test_blank_pages_and_cross_page_recovery_without_legacy_baseline():
    b = volume("访谈对象回忆时", "已经搬家。", "", "时间有待核实。")
    work = intake.prepare(b, "m", guard)
    history, ledger, summary = work.start()
    assert work.plan["blank"] == [3]
    assert summary["counts"]["need_first"] == 2 and not ledger["replies"]
    compiler = intake.compiler
    queue = work.queue
    job = queue["runs"][0]
    rows = intake.reading_queue.reopen(b, work.plan, work.atlas, queue, 0, "m", guard)
    assert b.verify(rows[0].proof) == ["访谈对象回忆时", "已经搬家。"]
    req = compiler.oc.cr.request(b, rows, 0, 1, "m")
    raw = answer(req, {"1":"访谈"})
    assert job["packets"][0]["input"] == req[0]
    progress = compiler.rp.project(queue, work.atlas, history, {req[0]:digest(raw)})
    entry = compiler.edition_entry(b, progress, [])
    _, _, now = work.recover(history, progress, entry, lambda *_:raw, guard)
    assert now["counts"]["need_second"] == now["counts"]["need_first"] == 1
    with pytest.raises(ValueError, match="changed_receipt"):
        work.recover(history, progress, entry, lambda *_:dict(raw, reply={"1":"论点"}), guard)
    with pytest.raises(ValueError, match="unknown_answer"):
        intake.prepare(b, "other", guard).recover(history, progress, entry, lambda *_:raw, guard)


@pytest.mark.parametrize("case", ["on", "off", "implicit", "paused", "late"])
def test_worker_uses_one_lease_and_stops_before_model(book, admin_user, settings, monkeypatch, case):
    from datetime import timedelta
    from django.utils import timezone
    from catalog import intelligence_tasks
    from catalog.services import intelligence, intelligence_provider
    from catalog.services.research import compilation_preflight as worker
    from ingestion.services.ai_client import AIConfiguration

    settings.MAC_INTELLIGENCE_ENABLED = True
    settings.INTELLIGENCE_EXECUTION = "local"
    settings.MAC_ORDERED_INTAKE_PROFILE = "" if case == "off" else "intake-test"
    config = AIConfiguration("fixture", "", "", "", "", "", 30, 1, 4096, (),
                             profile_key="intake-test", model="local-test")
    monkeypatch.setattr(intelligence_provider, "configuration", lambda *a: config)
    monkeypatch.setattr(intelligence, "configuration", lambda *a: config)
    doc = book[2][0].document_revision
    knowledge_compilation.configure(doc, admin_user, scope={"mode":"whole"},
                                    profile_key="" if case == "implicit" else config.profile_key)
    sub = intake.KnowledgeCompilation.objects.get()
    run = sub.latest_run
    original = worker.subscription_plan
    reached = []

    def before_model(current, cfg, lease):
        reached.append(current.pk)
        if case == "on":
            first = current.artifacts.get()
            assert worker.record(current, cfg, lease).pk == first.pk
        raise knowledge_compilation.AgentStagePending()

    def interrupt(*args):
        result = original(*args)
        if case == "paused":
            sub.enabled = False
            sub.save(update_fields=["enabled"])
        if case == "late":
            run.demand.lease_expires_at = timezone.now()-timedelta(seconds=1)
            run.demand.save(update_fields=["lease_expires_at"])
        return result

    monkeypatch.setattr(worker, "subscription_plan", interrupt)
    monkeypatch.setattr(intelligence, "execute", before_model)
    intelligence_tasks.execute_curation.run(str(run.pk), run.version)
    run.refresh_from_db()
    assert reached == ([run.pk] if case in {"on", "off", "implicit"} else []), run.error
    if case == "on":
        receipt = run.artifacts.get()
        assert receipt.unit == f"ordered-intake:{run.version}" and receipt.usage == {"model_calls":0}
        assert receipt.output["state"] == "planned" and receipt.output["counts"]["lines"] == 2
        assert receipt.output_hash == digest(receipt.output)
        assert run.demand.state == "completed"
    else:
        assert not run.artifacts.exists()
    assert run.status != "succeeded"
