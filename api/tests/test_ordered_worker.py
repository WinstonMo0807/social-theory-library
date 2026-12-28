"""Exercise the normal task and leases. The in-memory provider never opens a network connection."""
from contextlib import contextmanager

import pytest

from catalog import intelligence_tasks, models
from catalog.services import intelligence, intelligence_provider, knowledge_compilation
from catalog.services.research import book_compilation as bc, ordered_worker as worker
from ingestion.services.ai_client import AIConfiguration
from tests.test_academic_reading import guard
from tests.test_weknora_standard import book


class FixtureReader:
    model = "m"
    check = staticmethod(guard)

    def __init__(self):
        self.calls = []
        self.stop = ""
        self.limit = 1

    @contextmanager
    def open(self, config):
        if self.stop == "admission":
            raise InterruptedError()
        yield self

    def read(self, store, work, history, ledger, records, group):
        start = len(self.calls)

        def request(req, values):
            handle = req[0]
            if store.get(handle) is None and len(self.calls) >= start + self.limit:
                return None
            def produce():
                self.calls.append(handle)
                if self.stop == "withdraw":
                    models.KnowledgeCompilation.objects.update(enabled=False)
                return dict(model=self.model, input=handle, reply=values,
                            request=worker.digest([self.model, *req[1:]]))
            raw = store.step("fixture", handle, produce, store.current)
            if self.stop == "saved":
                raise InterruptedError()
            return raw

        def first(req, expected=None):
            if expected:
                return store.fetch(req[0], expected)
            return request(req, {i:"论点" for i in req[2]["逐句"]})

        def second(rows, packet, a, b):
            req = bc.oc.request(work.book, rows, a, b, self.model)
            raw = request(req, dict(判断=[], 待查="发言者待核"))
            if raw is not None:
                yield bc.oc.bind(work.book, rows, packet, a, b, self.model, raw)

        return bc.advance(work.book,work.plan,work.atlas,work.queue,history,ledger,records,
                          group,guard,first,second)


@pytest.fixture
def task(book, settings, admin_user, monkeypatch):
    reader = FixtureReader()
    settings.MAC_INTELLIGENCE_ENABLED = True
    settings.INTELLIGENCE_EXECUTION = "local"
    settings.MAC_ORDERED_INTAKE_PROFILE = "ordered-test"
    settings.MAC_ORDERED_READER = reader.open
    config = AIConfiguration("fixture", "", "", "", "", "", 30, 1, 4096, (),
                             profile_key="ordered-test", model="local-test")
    monkeypatch.setattr(intelligence_provider, "configuration", lambda *a: config)
    monkeypatch.setattr(intelligence, "configuration", lambda *a: config)
    monkeypatch.setattr(intelligence, "execute", lambda *a:pytest.fail("duplicate inference"))
    knowledge_compilation.configure(book[2][0].document_revision, admin_user,
                                    scope={"mode":"whole"}, profile_key=config.profile_key)
    run = models.KnowledgeCompilation.objects.get().latest_run
    return run, reader


def fire(run):
    intelligence_tasks.execute_curation.run(str(run.pk), run.version)
    run.refresh_from_db()


def test_resume_reopens_source_without_planning_entire_book_again(task, monkeypatch):
    from unittest.mock import Mock
    run, reader = task
    fresh = Mock(wraps=worker.authorized_volume)
    assign = Mock(wraps=worker.intake._assign)
    plan = Mock(wraps=worker.intake.reading_queue.prepare)
    monkeypatch.setattr(worker, "authorized_volume", fresh)
    monkeypatch.setattr(worker.intake, "_assign", assign)
    monkeypatch.setattr(worker.intake.reading_queue, "prepare", plan)
    fire(run)
    assert worker._QUEUE.entry and run.status == "waiting"
    fire(run)
    assert run.status == "partial" and worker._QUEUE.entry is None
    assert fresh.call_count == 2 and assign.call_count == plan.call_count == 1
    assert len(reader.calls) == 2


def test_withdrawal_between_steps_blocks_warm_queue(task, monkeypatch):
    run, reader = task
    fire(run)
    assert worker._QUEUE.entry
    monkeypatch.setattr(worker._QUEUE, "load", lambda *a: pytest.fail("revoked plan reused"))
    asset = run.document_revision.asset
    asset.access_status = "private"
    asset.save(update_fields=["access_status"])
    fire(run)
    assert run.status == "failed" and len(reader.calls) == 1
    assert run.coverage["ordered_counts"]["second"] == 0


def test_advance_by_original_demand_and_resume_only_unanswered(task):
    run, reader = task
    first = run.version
    fire(run)
    assert run.version == first+1 and run.status == "waiting", run.error
    assert run.coverage["ordered_counts"] == dict(lines=2, first=2, second=0, drafts=0)
    intelligence_tasks.execute_curation.run(str(run.pk), first)
    assert len(reader.calls) == 1
    fire(run)
    assert len(reader.calls) == len(set(reader.calls)) == 2
    assert run.status == "partial" and run.coverage["ordered_counts"]["second"] == 2, run.error
    assert run.coverage["interpretation_status"] == "pending_human_review"
    assert not run.coverage["analysis_complete"] and run.artifacts.count() == 3
    assert models.CurationRun.objects.count() == 1


def test_recover_between_receipt_and_chapter_commit(task, admin_user):
    run, reader = task
    reader.stop = "saved"
    fire(run)
    assert run.status == "waiting_resource" and run.artifacts.get().status == "waiting", run.error
    reader.stop = ""
    intelligence.control_run(run.pk, admin_user, "resume")
    run.refresh_from_db()
    fire(run)
    assert run.status == "partial" and len(reader.calls) == len(set(reader.calls)) == 2, run.error


def test_disabled_during_model_call_never_binds_answer(task):
    run, reader = task
    reader.stop = "withdraw"
    fire(run)
    assert run.status == "failed" and not run.artifacts.exists()
    assert len(reader.calls) == 1


def test_lost_plugin_is_a_wait_not_a_second_reader(task, admin_user, settings):
    run, reader = task
    reader.stop = "admission"
    fire(run)
    assert run.status == "waiting_resource" and run.coverage["ordered_owner"] == worker.VERSION
    settings.MAC_ORDERED_READER = None
    intelligence.control_run(run.pk, admin_user, "resume")
    run.refresh_from_db()
    fire(run)
    assert run.status == "waiting_resource" and not reader.calls and not run.artifacts.exists()


def test_corrupt_receipt_stops_before_new_inference(task):
    run, reader = task
    fire(run)
    run.artifacts.filter(stage=2).update(output_hash="0"*64)
    fire(run)
    assert run.status == "failed" and len(reader.calls) == 1
    assert worker._QUEUE.entry is None


def check_subscription_desk(run, admin_user, reader_user, monkeypatch):
    import research_desk as app
    import sequence_desk
    from catalog.services.research import subscription_review as review

    monkeypatch.setattr(sequence_desk, "guard", lambda:lambda *args:None)
    monkeypatch.setattr(review, "authorized_volume", worker.authorized_volume)
    ed = str(run.edition_id)
    request = dict(op="researchDesk", discourse=True, view="sequence", section="continuous",
                   focus="subscription_gaps", mode="book_review", editions=[ed], query="")
    with pytest.raises(PermissionError):
        app.serve(reader_user, request)
    with pytest.raises(ValueError, match="unavailable_subscription"):
        app.serve(admin_user, dict(request, editions=[ed, "other"]))
    listing = app.serve(admin_user, dict(request, editions=[]))
    assert [r["id"] for r in listing["shelf"]] == [ed] and not listing["blocks"]
    result = app.serve(admin_user, request)
    block, = result["blocks"]
    row = run.artifacts.get(stage=1, error__code="ordered_manual")
    location, = row.error["locations"]
    assert block["id"] == location["card"]
    proof, = (p for p in block["proofs"] if p["role"] == "待核原句")
    page = models.RevisionPage.objects.get(document_revision=run.document_revision,
                                            page_number=proof["page"])
    assert proof["exact"] and proof["exact"] == page.text[proof["start"]:proof["end"]]
    assert proof["url"].endswith(f'?page={proof["page"]}&revision={run.document_revision_id}')
    assert app.serve(admin_user, dict(request, query=proof["exact"]))["blocks"] == [block]
    assert not app.serve(admin_user, dict(request, query="No such sentence"))["blocks"]
    with pytest.raises(ValueError, match="stale_cursor"):
        app.serve(admin_user, dict(request, cursor=[0, ed, "different"]))
    earlier = review.shelf(admin_user)[ed]
    type(run).objects.filter(pk=run.pk).update(coverage=dict(run.coverage, next_group=0))
    with pytest.raises(models.KnowledgeCompilation.DoesNotExist):
        review.reopen(admin_user, ed, earlier, guard)
    with pytest.raises(ValueError, match="wrong_group"):
        app.serve(admin_user, request)
    type(run).objects.filter(pk=run.pk).update(coverage=run.coverage)
    subs = models.KnowledgeCompilation.objects.all()
    for field, value in (("pending_refresh", True), ("enabled", False)):
        subs.update(**{field:value})
        assert not app.serve(admin_user, dict(request, editions=[]))["shelf"]
        subs.update(**{field:not value})
    retry = run.artifacts.filter(stage=2, usage__incomplete=True).last()
    changed = dict(retry.output, request="a"*64)
    run.artifacts.filter(pk=retry.pk).update(output=changed, output_hash=worker.digest(changed))
    with pytest.raises(ValueError, match="changed_manual_gap"):
        app.serve(admin_user, request)
    asset = run.document_revision.asset
    asset.access_status = "private"
    asset.save(update_fields=["access_status"])
    assert not app.serve(admin_user, dict(request, editions=[]))["shelf"]


@pytest.mark.parametrize("stop", ["", "missing", "length", "pause", "manual", "manual_tampered",
                                  "manual_location", "manual_mixed", "manual_restart"])
def test_live_reader_path_with_synthetic_terminal_frames(task, admin_user, reader_user, monkeypatch, stop):
    """Use the normal role, split, replay and lease code with an in-memory HTTP transport."""
    from collections import Counter
    from pathlib import Path
    import json
    import httpx
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    import deep_jobs, theory_local, resource_cycle, d2_discourse
    from d2_chapter_budget import ChapterBudget
    from maintenance import subscription_reading as adapter
    run, reader = task
    reader.model = adapter.Local.model
    http = httpx.Client
    sent, observed = [], []

    def send(request):
        assert request.url.host == "127.0.0.1"
        if request.url.path == "/api/tags":
            return httpx.Response(200, json=dict(models=[dict(name=adapter.NAME, digest=reader.model)]))
        assert request.url.path == "/api/chat"
        payload = json.loads(request.content)
        assert payload["keep_alive"] == "5s"
        data = json.loads(payload["messages"][-1]["content"])
        first = "逐句" in data
        sent.append(first)
        clipped = (len(sent) == 2 and stop == "length" or
                   stop.startswith("manual") and len(sent) in (2, 3) or
                   stop == "manual_mixed" and len(sent) == 4)
        result = ({i:"论点" for i in data["逐句"]} if first else dict(判断=[], 待查="发言者待核"))
        metrics = dict(eval_count=payload["options"]["num_predict"] if clipped else 23, prompt_eval_count=70,
                       load_duration=100, prompt_eval_duration=200, eval_duration=300,
                       total_duration=650, private_info="模型的多余字段")
        if stop == "missing":
            metrics.update(load_duration=-1, prompt_eval_duration=True, total_duration=None)
            del metrics["eval_duration"]
        reply = "{" if clipped else json.dumps(result)
        frames = [dict(model=adapter.NAME, done=False, message=dict(content=reply)),
                  dict(model=adapter.NAME, done=True, message=dict(content=""),
                       done_reason="length" if clipped else "stop", **metrics)]
        return httpx.Response(200, text="\n".join(json.dumps(row) for row in frames))

    def start(*args):
        local = theory_local.Local(guard, observed.append)
        local.usage = Counter()
        return local

    def read(store, work, history, ledger, records, group):
        parent = ChapterBudget(store, lambda _: dict(pressure="normal", swap=0))
        def admit(calls):
            if stop == "pause" and calls == 2:
                raise InterruptedError()
        budget = adapter.MeasuredBudget(parent, lambda:1, admit=admit)
        return adapter.compile_book.run_group(store, guard, budget, store.current, work.book,
            work.plan, work.atlas, work.queue, history, ledger, records, group, 1)

    monkeypatch.setattr(httpx, "Client", lambda **kw: http(transport=httpx.MockTransport(send), **kw))
    monkeypatch.setattr(deep_jobs, "start_model", start)
    monkeypatch.setattr(resource_cycle, "inactive", lambda:True)
    monkeypatch.setattr(d2_discourse, "resident", lambda *_:[])
    monkeypatch.setattr(d2_discourse, "cooldown", lambda *_:None)
    if stop.startswith("manual"):
        from catalog.services.academic_reading import Volume
        original = worker.authorized_volume

        def chapters(*args):
            book = original(*args)
            if stop == "manual_mixed":
                return book
            heads = [dict(page=p.number, start=0, id=str(p.number), kind="chapter",
                          order=p.number, title=p.text, parent=None) for p in book.pages]
            return Volume(book.source, book.pages, heads)

        monkeypatch.setattr(worker, "authorized_volume", chapters)
        monkeypatch.setattr(adapter, "mac_level", lambda:1)
        monkeypatch.setattr(adapter.preflight, "reserve", lambda *a, **kw:None)
        monkeypatch.setattr(adapter.preflight, "before_stream", lambda *a, **kw:None)
        monkeypatch.setattr(adapter.shelf_session, "require_ready", lambda *a:None)
        monkeypatch.setattr(adapter.shelf_session, "limited", lambda store, check:
            (check, ChapterBudget(store, lambda _: dict(pressure="normal", swap=0))))
        reader.read = adapter.Local(guard).read
        finish = worker._finish
        if stop == "manual_restart":
            def interrupt(*args):
                raise InterruptedError()
            monkeypatch.setattr(worker, "_finish", interrupt)
        fire(run)
        if stop == "manual_restart":
            assert run.status == "waiting_resource" and not run.artifacts.filter(stage=1).exists()
            monkeypatch.setattr(worker, "_finish", finish)
            intelligence.control_run(run.pk, admin_user, "resume")
            run.refresh_from_db()
            with monkeypatch.context() as mp:
                mp.setattr(adapter.preflight, "reserve", lambda *a, **k:pytest.fail("unexpected admission"))
                fire(run)
        if stop == "manual_mixed":
            assert sent == [True, False, False, False] and run.coverage["next_group"] == 0
            assert not run.artifacts.get(stage=1).error
            fire(run)
            assert sent == [True, False, False, False, False], run.error
            assert run.status == "partial" and run.error["code"] == "ordered_manual"
            assert run.coverage["ordered_counts"]["second"] == 1
            assert len(run.artifacts.get(stage=1).error["locations"]) == 1
            check_subscription_desk(run, admin_user, reader_user, monkeypatch)
            assert len(sent) == 5
            return
        assert sent == [True, False, False], (sent, run.error)
        assert run.status == "waiting" and run.coverage["ordered_counts"]["second"] == 0, run.error
        first = run.artifacts.get(stage=1)
        if stop == "manual_location":
            first.error["locations"][0]["segments"][0]["start"] += 1
            first.save(update_fields=["error"])
        if stop == "manual_tampered":
            row = run.artifacts.filter(stage=2).last()
            changed = dict(row.output, request="f"*64)
            run.artifacts.filter(pk=row.pk).update(output=changed, output_hash=worker.digest(changed))
        fire(run)
        if stop in ("manual_tampered", "manual_location"):
            assert run.status == "failed" and len(sent) == 3
            assert run.error["message"] == "changed_manual_gap"
            return
        assert sent == [True, False, False, True, False], (sent, run.error)
        assert run.status == "partial" and not run.coverage["analysis_complete"]
        assert run.coverage["ordered_counts"] == dict(lines=2, first=2, second=1, drafts=0)
        assert run.coverage["next_group"] == 2 and first.output["counts"]["need_second"] == 1
        assert first.error["code"] == run.error["code"] == "ordered_manual"
        location, = first.error["locations"]
        assert location["segments"][0]["page_number"] == 1
        assert "text" not in location["segments"][0]
        assert run.artifacts.get(unit="ordered-group:1").output["counts"]["second"] == 1
        assert run.artifacts.filter(stage=2, usage__incomplete=True).count() == 2
        check_subscription_desk(run, admin_user, reader_user, monkeypatch)
        assert len(sent) == 5
        return
    reader.read = read
    fire(run)
    if stop == "pause":
        assert run.status == "waiting_resource" and sent == [True], run.error
        saved = run.artifacts.get(stage=2)
        intelligence.control_run(run.pk, admin_user, "resume")
        run.refresh_from_db()
        fire(run)
        assert sent == [True, False] and run.artifacts.get(pk=saved.pk).usage == saved.usage
    assert run.status == "partial" and run.coverage["ordered_counts"]["second"] == 2, run.error
    rows = list(run.artifacts.filter(stage=2))
    assert len(rows) == len(observed) == len(sent) == (4 if stop == "length" else 2)
    from catalog.services.intelligence_queries import run_data
    visible = run_data(run, admin_user, detail=True)["artifacts"]
    assert sum(r["usage"].get("model_calls", 0) for r in visible) == len(sent)
    assert len({row.cache_key for row in rows}) == len(rows)
    for index, (row, actual) in enumerate(zip(rows, observed, strict=True)):
        usage = row.usage
        assert usage["model_calls"] == 1 and usage["cost"] is None
        assert usage["incomplete"] == (stop == "length" and index == 1)
        assert usage["incomplete"] == (row.output.get("issue") == "incomplete")
        counters = dict(prompt_eval_count=actual["prompt"], eval_count=actual["generated"])
        if stop != "missing":
            counters.update(load_duration=100, prompt_eval_duration=200, eval_duration=300, total_duration=650)
        assert usage["tokens"] == counters and 0 <= row.elapsed_ms <= actual["ms"] + 1


@pytest.mark.parametrize("case", ["clean", "legacy", "cutoff", "new_first", "new_second"])
def test_local_recovery_before_model_admission(task, admin_user, monkeypatch, case):
    """Clean starts skip discovery. Crash receipts must advance without a model reservation."""
    from pathlib import Path
    from unittest.mock import Mock
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from maintenance import subscription_reading as adapter

    run, reader = task
    reader.model = adapter.Local.model
    if case == "new_first":
        reader.stop = "saved"
    fire(run)
    if case == "new_second":
        reader.stop = "saved"
        fire(run)
    recovering = case in ("new_first", "new_second")
    if recovering:
        assert run.status == "waiting_resource"
        intelligence.control_run(run.pk, admin_user, "resume")
        run.refresh_from_db()
    else:
        checkpoint = run.artifacts.get(stage=1)
        assert checkpoint.cache_key != worker.digest(checkpoint.input_manifest)
        if case == "legacy":
            run.artifacts.filter(pk=checkpoint.pk).update(cache_key=worker.digest(checkpoint.input_manifest))
        if case == "cutoff":
            row = run.artifacts.get(stage=2)
            row.pk = None
            row.output = dict(request="a"*64, issue="incomplete")
            row.output_hash = worker.digest(row.output)
            row.cache_key = worker.digest(["ordered-truncation", row.output["request"]])
            row.unit = "answer:" + row.cache_key
            row.status = "waiting"
            row.save(force_insert=True)

    reserve = Mock(side_effect=InterruptedError)
    sweep = Mock(wraps=adapter.replay)
    monkeypatch.setattr(adapter, "replay", sweep)
    monkeypatch.setattr(adapter.preflight, "reserve", reserve)
    monkeypatch.setattr(adapter.shelf_session, "limited", lambda store, check:(check, None))
    reader.read = adapter.Local(guard).read
    fire(run)
    assert sweep.call_count == int(case != "clean"), run.error
    assert reserve.call_count == int(not recovering)
    assert len(reader.calls) == (2 if case == "new_second" else 1)
    if recovering:
        assert run.status == ("partial" if case == "new_second" else "waiting"), run.error
        assert run.coverage["ordered_counts"]["second"] == (2 if case == "new_second" else 0)
        checkpoint = run.artifacts.get(stage=1)
        assert checkpoint.cache_key != worker.digest(checkpoint.input_manifest)
        assert not run.artifacts.filter(stage=2).exclude(status="succeeded").exists()
    else:
        assert run.status == "waiting_resource", run.error

    from catalog.services.intelligence_queries import run_data
    visible = run_data(run, admin_user, detail=True)["artifacts"]
    saved, = (row for row in visible if row["stage"] == 1)
    assert "cache_key" not in saved and set(saved["output"]) == {"root", "counts", "replies", "entry"}


def test_coordinated_only_local_profile(monkeypatch, tmp_path):
    from dataclasses import replace
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from maintenance import subscription_reading as adapter
    from maintenance import stl_schedule
    from theory_local import NAME

    # The real Mac folder, socket and model are never opened by this test.
    broker = tmp_path/"scheduler"
    broker.mkdir(mode=0o700)
    (broker/"book-session.lock").touch(mode=0o600)
    job = tmp_path/"task"
    job.mkdir(mode=0o700)
    (job/"progress.json").write_text('{"phase":"batch1"}')
    (job/"progress.json").chmod(0o600)
    monkeypatch.setattr(stl_schedule, "BROKER", broker)
    monkeypatch.setattr(stl_schedule, "JOB", job)
    config = AIConfiguration("ollama","http://127.0.0.1:11434","","","","",30,1,4096,(),model=NAME)
    for wrong in (replace(config,public_endpoint=True), replace(config,base_url="http://127.0.0.1:11435"),
                  replace(config,model="other")):
        with pytest.raises(ValueError,match="profile"):
            with adapter.local_session(wrong):
                pytest.fail()
    with pytest.raises(InterruptedError,match="scheduled_work_first"):
        with adapter.local_session(config):
            pytest.fail()
