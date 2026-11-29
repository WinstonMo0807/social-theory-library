"""P6 recovery checks over the real SQL ledger; no model calls."""
from uuid import uuid4
import pytest
from catalog.services import discovery_indexing as indexing
from catalog.services.discovery_projection import DiscoveryIndexError
from ingestion.models import ProcessingJob
from tests.test_discovery_sessions_v308 import fixture_source

pytestmark=pytest.mark.django_db


@pytest.mark.parametrize('completion_seconds', [.04, .75])
def test_short_receipt_wait_observes_async_completion(monkeypatch, completion_seconds):
    clock = [0.0]
    requests = []
    monkeypatch.setattr(indexing.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(indexing.time, 'sleep', lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    def meili(method, path, **kwargs):
        requests.append((method, path))
        return {'status': 'succeeded' if clock[0] >= completion_seconds else 'enqueued'}
    monkeypatch.setattr(indexing, 'meili', meili)
    result = indexing.wait_index_task({'taskUid': 82}, timeout=1)
    assert result['status'] == 'succeeded' and completion_seconds <= clock[0] < 1
    assert len(requests) >= 2 and set(requests) == {('GET', '/tasks/82')}


def test_short_receipt_wait_keeps_original_deadline(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(indexing.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(indexing.time, 'sleep', lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr(indexing, 'meili', lambda *args, **kwargs: {'status': 'processing'})
    with pytest.raises(DiscoveryIndexError) as exc:
        indexing.wait_index_task({'taskUid': 82}, timeout=1)
    assert exc.value.code == 'write_timeout' and clock[0] == pytest.approx(1)


@pytest.mark.parametrize('status', ['failed', 'canceled'])
def test_short_receipt_wait_preserves_terminal_failure(monkeypatch, status):
    monkeypatch.setattr(indexing, 'meili', lambda *args, **kwargs: {'status': status})
    monkeypatch.setattr(indexing.time, 'sleep', lambda seconds: pytest.fail('terminal failure should not wait'))
    with pytest.raises(DiscoveryIndexError) as exc:
        indexing.wait_index_task({'taskUid': 82}, timeout=1)
    assert exc.value.code == 'write_failed'


def test_vector_ack_is_not_ready_until_receipt_succeeds(monkeypatch):
    _,_,_,docs=fixture_source(1);doc=docs[0]
    doc.keyword_ready=True;doc.vector_ready=False;doc.save()
    header={'source_type':doc.source_type,'source_id':str(doc.source_id),'source_revision':doc.source_revision}
    job=ProcessingJob.objects.create(job_type='discovery_index',status='running',task_id=str(uuid4()),stats={
        'semantic_write':{'task_uid':17,'documents':{str(doc.pk):doc.input_hash}}})
    monkeypatch.setattr(indexing,'_is_current',lambda *args:True)
    def timeout(*args,**kwargs): raise DiscoveryIndexError('write_timeout')
    monkeypatch.setattr(indexing,'wait_index_task',timeout)
    with pytest.raises(DiscoveryIndexError): indexing._finish_semantic_write(job,doc.generation,header)
    doc.refresh_from_db();job.refresh_from_db()
    assert not doc.vector_ready and job.stats['semantic_write']['task_uid']==17
    monkeypatch.setattr(indexing,'wait_index_task',lambda *args,**kwargs:{'status':'succeeded'})
    indexing._finish_semantic_write(job,doc.generation,header)
    doc.refresh_from_db();job.refresh_from_db()
    assert doc.vector_ready and 'semantic_write' not in job.stats


def test_old_task_cannot_accept_vector_receipt(monkeypatch):
    _,_,_,docs=fixture_source(1);doc=docs[0]
    job=ProcessingJob.objects.create(job_type='discovery_index',status='running',task_id=str(uuid4()),stats={
        'semantic_write':{'task_uid':18,'documents':{str(doc.pk):doc.input_hash}}})
    monkeypatch.setattr(indexing,'_is_current',lambda *args:False)
    monkeypatch.setattr(indexing,'wait_index_task',lambda *args,**kwargs:pytest.fail('stale task polled external receipt'))
    with pytest.raises(DiscoveryIndexError) as exc:
        indexing._finish_semantic_write(job,doc.generation,{})
    assert exc.value.code=='superseded'


def test_source_job_waits_for_vector_receipt_without_spending_retry(monkeypatch):
    _,_,_,docs=fixture_source(1);doc=docs[0]
    doc.keyword_ready=True;doc.vector_ready=False;doc.save()
    receipt={'task_uid':73,'documents':{str(doc.pk):doc.input_hash}}
    job=ProcessingJob.objects.create(job_type='discovery_index',status='pending',task_id=str(uuid4()),attempt=2,
        stats={'action':'source','generation_id':str(doc.generation_id),'completed_units':7,'semantic_write':receipt})
    header={'source_type':doc.source_type,'source_id':str(doc.source_id),'source_revision':doc.source_revision}
    polls=[]
    def wait(payload,**kwargs):
        polls.append(payload['taskUid'])
        if len(polls)==1:raise DiscoveryIndexError('write_timeout')
        return {'status':'succeeded'}
    def process(current,generation):
        indexing._finish_semantic_write(current,generation,header)
        return True
    monkeypatch.setattr(indexing,'wait_index_task',wait)
    monkeypatch.setattr(indexing,'_is_current',lambda *args:True)
    monkeypatch.setattr(indexing,'process_source',process)
    monkeypatch.setattr(indexing,'finish_builds',lambda:None)
    monkeypatch.setattr(indexing,'_dispatch',lambda *args,**kwargs:None)
    original_task=job.task_id
    indexing._run_job(job.pk,original_task)
    job.refresh_from_db();doc.refresh_from_db()
    assert job.status=='pending' and job.error_code=='waiting_index' and job.attempt==2
    assert job.task_id!=original_task and job.stats['semantic_write']==receipt
    assert job.stats['completed_units']==7 and not doc.vector_ready
    indexing._run_job(job.pk,job.task_id)
    job.refresh_from_db();doc.refresh_from_db()
    assert job.status=='succeeded' and job.attempt==2 and doc.vector_ready
    assert polls==[73,73] and 'semantic_write' not in job.stats


@pytest.mark.parametrize('code,receipt', [('write_timeout',{}),('write_failed',{'semantic_write':{'task_uid':74}})])
def test_unrecoverable_write_error_still_fails_source_job(monkeypatch,code,receipt):
    _,_,_,docs=fixture_source(1);doc=docs[0]
    job=ProcessingJob.objects.create(job_type='discovery_index',status='pending',task_id=str(uuid4()),attempt=0,
        stats={'action':'source','generation_id':str(doc.generation_id),'source_type':doc.source_type,
               'source_id':str(doc.source_id),**receipt})
    def fail(*args):raise DiscoveryIndexError(code)
    monkeypatch.setattr(indexing,'process_source',fail)
    indexing._run_job(job.pk,job.task_id)
    job.refresh_from_db()
    assert job.status=='failed' and job.error_code==code and job.attempt==1


@pytest.mark.parametrize("keyword_only, vectors, expected_status", [
    (False, 0, "pending"), (False, 1, "succeeded"), (True, 0, "succeeded"),
])
def test_explicit_reindex_honors_requested_vector_coverage(keyword_only, vectors, expected_status):
    from django.utils import timezone

    from catalog.services.document_intelligence import document_text_checksum

    edition, asset, _, docs = fixture_source(1)
    revision = edition.active_catalog_revision.document_revision
    revision.text_checksum = document_text_checksum(asset)
    revision.save(update_fields=["text_checksum"])
    generation = docs[0].generation
    job = indexing.request_source_reindex(revision, generation=generation, keyword_only=keyword_only)
    original_task = job.task_id
    job.status = "succeeded"
    job.stats = {**job.stats, "completed_units": 1, "semantic_waiting": {"code": "keyword_worker"}}
    job.save()
    indexing.DiscoverySourceState.objects.filter(job=job).update(
        indexed_at=timezone.now(), coverage_verified_at=timezone.now(), expected_count=1,
        completed_count=1, keyword_count=1, vector_count=vectors,
    )

    replay = indexing.request_source_reindex(revision, generation=generation, keyword_only=keyword_only)
    assert replay.pk == job.pk and replay.status == expected_status
    if replay.status == "pending":
        assert replay.task_id != original_task
        assert replay.stats["completed_units"] == 0 and "semantic_waiting" not in replay.stats
    else:
        assert replay.task_id == original_task and replay.stats["completed_units"] == 1
