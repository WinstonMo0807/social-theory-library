"""Run with the native Python, an uninstalled .app and an isolated QA SQLite template."""
from pathlib import Path
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile


def check(app, template, temp):
    resources = app / "Contents/Resources"
    operations = temp / "ops"
    operations.mkdir()
    db = temp / "qa.sqlite3"
    src = sqlite3.connect(template.resolve().as_uri() + "?mode=ro", uri=True)
    dest = sqlite3.connect(db)
    src.backup(dest)
    dest.close()
    src.close()
    config = {"DJANGO_ALLOWED_HOSTS":"localhost,testserver", "DATABASE_URL":"sqlite:///"+str(db),
              "CACHE_URL":"", "DJANGO_SECRET_KEY":secrets.token_hex(48),
              "REDIS_URL":"redis://127.0.0.1:1/0", "DJANGO_SETTINGS_MODULE":"config.settings"}
    (operations / "service.py").write_text("def webenv():\n    return " + repr(config))
    os.environ.update(config)
    sys.path.insert(0, str(resources / "api"))
    import django
    django.setup()
    from django.db import connection
    from django.utils.timezone import now
    from accounts.models import User
    assert Path(connection.settings_dict["NAME"]).resolve() == db.resolve()
    with subprocess.Popen([sys.executable, "-B", resources/"bridge.py", temp],
                           text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        def call(op, **values):
            print(json.dumps(dict(op=op, **values)), file=process.stdin, flush=True)
            result = json.loads(process.stdout.readline())
            print(op, result.get("code", "ok"))
            return result
        for action in ("status", "start", "stop"):
            assert call("weknora", action=action)["code"] == 401
        for role in ("reader", "admin"):
            name = "stl-test-" + role
            password = secrets.token_urlsafe(32)
            user = User.objects.create_user(username=name, email=name+"@example.test",
                password=password, role=role, is_staff=role=="admin", email_verified_at=now())
            logged = call("login", name=user.email, password=password)
            if role == "reader":
                assert logged["code"] == 403
                assert call("weknora", action="status")["code"] == 401
                continue
            assert logged["value"]["name"] == name
            state = call("weknora", action="status")["value"]
            assert len(state["services"]) == 7 and "calls" in state
            assert call("weknora", action="unknown")["code"] == 503
            user.token_version += 1
            user.save(update_fields=["token_version"])
            assert call("weknora", action="status")["code"] in (401, 403)
        process.stdin.close()
        assert process.wait(timeout=10) == 0
    connection.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as dest:
        check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]), Path(dest))
