"""Single upload owner, released by PostgreSQL when the process disappears.

No expiry-based takeover of a live worker. SQLite's lock is process-local and
exists only for isolated development, never as a production ownership claim.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import threading

from django.db import connection


class UploadExecutionLost(RuntimeError):
    pass


_local_lock = threading.RLock()
_active = ContextVar("stl_upload_execution", default=None)


@contextmanager
def upload_writer(item_id):
    key = int.from_bytes(sha256(f"stl:upload:{item_id}".encode()).digest()[:8], "big", signed=True)
    acquired, original = False, None
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [key])
            acquired = bool(cursor.fetchone()[0])
        original = connection.connection
    else:
        # ponytail: one process-local lock; production always uses PostgreSQL.
        acquired = _local_lock.acquire(blocking=False)
    try:
        yield acquired
    finally:
        if acquired and original is not None:
            if connection.connection is original and not original.closed:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(%s)", [key])
        elif acquired:
            _local_lock.release()


def assert_execution_current(item_id=None):
    current = _active.get()
    if current is None:
        return
    key, task_id, original = current
    if item_id is not None and str(item_id) != key:
        raise UploadExecutionLost("入库执行身份不匹配。")
    if connection.connection is not original:
        raise UploadExecutionLost("数据库执行会话已丢失，旧执行者不能继续写入。")
    from ingestion.models import UploadItem
    state = UploadItem.objects.filter(pk=key).values("dispatch_task_id", "status").first()
    if (state is None or state["dispatch_task_id"] != task_id
            or state["status"] in {UploadItem.Status.DELETED, UploadItem.Status.WITHDRAWN}):
        raise UploadExecutionLost("入库任务已取消或被替代。")


@contextmanager
def upload_execution(item_id, task_id):
    with upload_writer(item_id) as acquired:
        if not acquired or _active.get() is not None:
            yield False
            return
        connection.ensure_connection()
        original = connection.connection
        token = _active.set((str(item_id), task_id, original))

        def guard(execute, sql, params, many, context):
            if connection.connection is not original:
                raise UploadExecutionLost("数据库执行会话已更换。")
            # Nested services can persist rows after slow external calls. Fence
            # those writes as well as the pipeline's explicit stage boundaries.
            if sql.lstrip().split(None, 1)[0].upper() in {"INSERT", "UPDATE", "DELETE", "REPLACE"}:
                assert_execution_current()
            return execute(sql, params, many, context)

        try:
            with connection.execute_wrapper(guard):
                assert_execution_current(item_id)
                yield True
        finally:
            _active.reset(token)


def broker_task_ids(task, item_id, *, limit=5000):
    """Complete bounded Redis queued + unacked snapshot, or unknown (None).

    Read only; no ack/dequeue/visibility restoration. Match the actual Kombu
    priority keys, routing and prefix. Unsupported transports fail closed.
    """
    import json
    from redis import Redis
    script = """
local count = redis.call('HLEN', KEYS[#KEYS])
for i=1,#KEYS-1 do count = count + redis.call('LLEN', KEYS[i]) end
if count > tonumber(ARGV[1]) then return false end
local queued = {}
for i=1,#KEYS-1 do
  local rows = redis.call('LRANGE', KEYS[i], 0, -1)
  for _,row in ipairs(rows) do table.insert(queued, row) end
end
return {queued, redis.call('HVALS', KEYS[#KEYS])}
"""
    try:
        app = task.app
        route = app.amqp.router.route({}, task.name, args=[str(item_id)])
        queue = route["queue"].name
        with app.connection_for_read() as conn:
            if conn.transport.driver_type != "redis":
                return None
            channel = conn.channel()
            try:
                prefix = channel.global_keyprefix or ""
                keys = [prefix + channel._q_for_pri(queue, priority) for priority in channel.priority_steps]
                keys.append(prefix + channel.unacked_key)
                # Raw client avoids applying Kombu's global key prefix twice.
                client = Redis(connection_pool=channel.client.connection_pool)
                snapshot = client.eval(script, len(keys), *keys, limit)
                if snapshot is None:
                    return None
                queued, unacked = snapshot
                messages = [json.loads(row) for row in queued]
                messages.extend(json.loads(row)[0] for row in unacked)
                ids = set()
                for message in messages:
                    value = message.get("headers", {}).get("id")
                    if not isinstance(value, str) or not value:
                        return None  # Unknown payload is not proof of absence.
                    ids.add(value)
                return ids
            finally:
                channel.close()
    except Exception:
        # Broker/auth/format failures are unknown, never an empty queue. Do not
        # include connection strings or message bodies in operational logs.
        return None
