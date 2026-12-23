"""Bounded encrypted handoff for a failed *final* write. No prompts or provider replay."""
from contextlib import contextmanager
import fcntl
import json
import os
from itertools import islice
from pathlib import Path
import stat
import tempfile

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.utils import timezone

from catalog.models import IntelligentInteraction as Interaction
from reading.services import encrypt_private_text, decrypt_private_text

FIELDS = ("conversation", "visible", "status", "elapsed_ms", "step_id", "continuation", "bindings")
LIMIT = 32
MAX_BYTES = 4_000_000


@contextmanager
def private_directory():
    # Only an operator-provisioned, dedicated local directory. Never use a public media path.
    root = Path(settings.STL_ARCHIVE_OUTBOX)
    if not root.is_absolute() or root.resolve(strict=True) != root or not settings.PRIVATE_DATA_ENCRYPTION_KEY.strip():
        raise ValueError
    for restricted in (settings.BASE_DIR.parent, settings.MEDIA_ROOT, settings.STATIC_ROOT, settings.STL_EDGE_STATE):
        if restricted and root.is_relative_to(Path(restricted).resolve()):
            raise PermissionError
    folder = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(folder)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PermissionError
        fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield root
    finally:
        os.close(folder)


def identity(row):
    return {"v":1, "id":str(row.pk), "request":str(row.request_id), "owner":row.owner_id,
            "policy":row.policy, "expires":row.expires_at.isoformat()}


def stage(row):
    # The caller already reports a gap even if this secondary write cannot be made.
    from .intelligent_capture import enabled
    if not enabled() or not settings.STL_ARCHIVE_OUTBOX:
        return
    with private_directory() as root:
        if len(list(islice(root.iterdir(), LIMIT))) >= LIMIT:
            return
        data = {**identity(row), "result":{key:getattr(row, key) for key in FIELDS}}
        blob = encrypt_private_text(json.dumps(data, ensure_ascii=False, cls=DjangoJSONEncoder))
        if len(blob) > MAX_BYTES:
            return
        path = root / (str(row.pk) + ".pending")
        if path.exists():
            return
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as draft:
            draft.write(blob)
            draft.flush()
            os.fsync(draft.fileno())
        os.replace(draft.name, path)


def recover(user):
    from . import intelligent_archive as archive, intelligent_capture as capture
    if not capture.enabled() or not archive.privileged(user) or not settings.STL_ARCHIVE_OUTBOX:
        return 0
    count = 0
    with private_directory() as root:
        for path in islice(root.glob("*.pending"), LIMIT):
            try:
                with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
                    info = os.fstat(f.fileno())
                    if (not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES
                            or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600):
                        raise ValueError
                    data = json.loads(decrypt_private_text(f.read(MAX_BYTES)))
                values = data.pop("result")
                if data["id"] != path.stem or set(values) != set(FIELDS):
                    raise ValueError
                with transaction.atomic():
                    row = Interaction.objects.select_for_update().get(pk=data["id"], owner__is_active=True,
                        hidden_at=None, expires_at__gt=timezone.now(), policy=settings.STL_ARCHIVE_NOTICE)
                    if identity(row) != data:
                        raise ValueError
                    if row.status in ("pending", "unknown") and not row.visible:
                        if not capture.capacity():
                            raise ValueError
                        for key, value in values.items():
                            setattr(row, key, value)
                        row.save(update_fields=(*FIELDS, "updated_at"))
                        archive.audit(user, "recover", row.pk)
                        count += 1
                    # If a process stopped just after commit, a duplicate file is harmless.
                    transaction.on_commit(lambda p=path: p.unlink(missing_ok=True))
            except Exception:
                capture.gap()
    return count
