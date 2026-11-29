"""Real isolated Redis delivery and PostgreSQL connection-loss checks."""
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from celery import Celery
from django.db import close_old_connections, connection, connections

from ingestion.models import UploadBatch, UploadItem
from ingestion.services.execution_guard import broker_task_ids, upload_execution, upload_writer


def require_lab():
    if os.environ.get("STL_CANDIDATE") != "mac-intelligence-20261117":
        pytest.skip("requires the isolated Mac intelligence lab")


def test_real_redis_priority_unacked_and_unknown_delivery(settings):
    require_lab()
    url = urlsplit(settings.CELERY_BROKER_URL)
    assert (url.hostname, url.port) == ("127.0.0.1", 16380)
    prefix = "acceptance-" + uuid4().hex + ":"
    app = Celery("isolated-recovery", broker=settings.CELERY_BROKER_URL, set_as_current=False)
    app.conf.update(task_default_queue="fixture", broker_transport_options={"global_keyprefix": prefix})
    def probe(item):
        return None
    task = app.task(name="isolated.recovery", shared=False)(probe)
    identity = str(uuid4())
    from redis import Redis
    client = Redis.from_url(settings.CELERY_BROKER_URL)
    try:
        assert broker_task_ids(task, "source") == set()
        task.apply_async(args=["source"], task_id=identity, priority=9)
        assert broker_task_ids(task, "source") == {identity}
        with app.connection_for_read() as conn:
            channel = conn.channel()
            message = channel.basic_get("fixture", no_ack=False)
            assert message.headers["id"] == identity
            assert broker_task_ids(task, "source") == {identity}, "unacked delivery is still present"
            message.ack()
            channel.close()
        assert broker_task_ids(task, "source") == set()
        client.lpush(prefix + "fixture", b"malformed")
        assert broker_task_ids(task, "source") is None
        client.delete(prefix + "fixture")
        client.lpush(prefix + "fixture", b"{}", b"{}")
        assert broker_task_ids(task, "source", limit=1) is None
    finally:
        keys = list(client.scan_iter(match=prefix + "*"))
        if keys:
            client.delete(*keys)
        app.close()
        client.close()


@pytest.mark.django_db(transaction=True)
def test_postgres_disconnect_releases_owner_but_fences_late_writer(admin_user):
    require_lab()
    assert connection.vendor == "postgresql"
    item = UploadItem.objects.create(batch=UploadBatch.objects.create(created_by=admin_user),
        source_filename="before.pdf", dispatch_task_id="original", dispatch_status="running")
    ready, resume = Event(), Event()
    backend = {}

    def old_worker():
        close_old_connections()
        try:
            with upload_execution(item.pk, "original") as acquired:
                assert acquired
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    backend["pid"] = cursor.fetchone()[0]
                ready.set()
                assert resume.wait(10)
                # A replacement Django connection must not inherit ownership.
                connection.close()
                connection.ensure_connection()
                UploadItem.objects.filter(pk=item.pk).update(source_filename="late-write.pdf")
        except Exception as exc:
            return type(exc).__name__
        finally:
            connections.close_all()
        return "unexpected_write"

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(old_worker)
        try:
            assert ready.wait(10)
            with upload_writer(item.pk) as acquired:
                assert not acquired
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_terminate_backend(%s, 5000)", [backend["pid"]])
                assert cursor.fetchone()[0]
            with upload_writer(item.pk) as acquired:
                assert acquired
                UploadItem.objects.filter(pk=item.pk).update(dispatch_task_id="replacement")
        finally:
            resume.set()
        assert future.result(timeout=10) == "UploadExecutionLost"
    item.refresh_from_db()
    assert item.source_filename == "before.pdf" and item.dispatch_task_id == "replacement"
