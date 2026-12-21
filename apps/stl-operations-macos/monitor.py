"""Short-lived current-site reader. One parent, one private pipe, no listener."""
import json
import os
from pathlib import Path
import plistlib
import select
import sys


def bootstrap(runtime):
    manifest = Path("/Library/LaunchDaemons/com.winston.stl.public-candidate.api.plist")
    release = Path(plistlib.loads(manifest.read_bytes())["WorkingDirectory"]).resolve(strict=True)
    if not release.is_relative_to((runtime / "private").resolve(strict=True)):
        raise RuntimeError
    api = release / "api"
    if not (api / "distribution/intelligent_budget.py").is_file():
        raise RuntimeError
    # The parent has already applied service.webenv(). Resolve the same settings as serve.py.
    sys.path.insert(0, str(api))
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
    os.environ["PGOPTIONS"] = "-c statement_timeout=3000 -c lock_timeout=500"
    import django
    django.setup()
    from distribution import intelligent_budget as live
    import ops_meter
    for k in ("MAX_COST", "UNIT", "CEILINGS", "INTERACTIVE", "DIALOG_LIMIT", "LIMIT", "ANSWER_COST", "STUDY_COST"):
        if getattr(live, k) != getattr(ops_meter, k):
            raise RuntimeError


def serve():
    from django.db import close_old_connections
    from rest_framework.exceptions import APIException
    from rest_framework_simplejwt.tokens import AccessToken
    from rest_framework_simplejwt.exceptions import TokenError
    from accounts.authentication import VersionedJWTAuthentication
    from intelligent_monitor import query

    while select.select([sys.stdin.buffer], [], [], 75)[0]:
        line = sys.stdin.buffer.readline(8193)
        if not line or len(line) > 8192 or not line.endswith(b"\n"):
            return
        try:
            close_old_connections()
            token, request = json.loads(line)
            actor = VersionedJWTAuthentication().get_user(AccessToken(token))
            result = {"value": query(actor, request)}
        except TokenError:
            result = {"code": 401}
        except APIException as exc:
            result = {"code": exc.status_code}
        except Exception:
            result = {"code": 503}
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
        if len(encoded) > 4_000_000:
            encoded = b'{"code":413}'
        sys.stdout.buffer.write(encoded + b"\n")
        sys.stdout.buffer.flush()
        del line, result, encoded


if __name__ == "__main__":
    bootstrap(Path(sys.argv[1]))
    serve()
