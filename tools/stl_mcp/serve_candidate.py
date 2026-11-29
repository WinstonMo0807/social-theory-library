"""Launch the existing protected nine-tool server on loopback only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

from candidate_endpoint import configuration, candidate_token
from candidate_run_state import write_receipt


def trusted_domain(config):
    """Keep the explicit authorization list across generator transitions."""
    trusted = {key: config[key] for key in ("actor_id", "token_version", "allowed_work_ids", "required_sections")}
    trusted["work_scope"] = "selected"
    current = config["model_artifact"]
    # Older candidate configurations named only the active generator. An
    # explicit list is authoritative: never re-add identities from old files.
    artifacts = config.get("allowed_model_artifacts", [current])
    if (not isinstance(artifacts, list) or not 1 <= len(artifacts) <= 8
            or any(not isinstance(value, str) or not value for value in artifacts)
            or not isinstance(current, str) or not current or current not in artifacts):
        raise ValueError("候选当前模型须在显式可信模型列表中，且列表最多8项。")
    trusted["allowed_model_artifacts"] = list(artifacts)
    if not trusted["allowed_work_ids"]:
        raise ValueError("候选MCP须列明隔离库中的授权作品。")
    return trusted


def prepare_configuration(directory, trusted, token, host, *, now=None):
    """Preserve previous authorization metadata before a restart or renewal."""
    now = int(time.time() if now is None else now)
    old_auth = directory / "auth.json"
    old_domain = directory / "domain.json"
    previous_auth = json.loads(old_auth.read_text()) if old_auth.exists() else None
    previous_domain = json.loads(old_domain.read_text()) if old_domain.exists() else None
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    same_token = bool(previous_auth and previous_auth.get("token_sha256") == token_hash)
    previous_expiry = previous_auth.get("expires_at") if previous_auth else None
    still_valid = same_token and type(previous_expiry) is int and previous_expiry > now
    auth = {"token_sha256": token_hash, "expires_at": previous_expiry if still_valid else now + 86400,
            "allowed_hosts": [host], "allowed_origins": []}
    changed = auth != previous_auth or trusted != previous_domain
    receipt = write_receipt(directory, "mcp-authorization-lineage", {
        "kind": "candidate_configuration_prepared_not_listener_verified", "recorded_at_epoch": now,
        "change": "initial" if previous_auth is None else "token_rotated" if not same_token else "expired_renewed" if not still_valid else "configuration_changed" if changed else "unchanged_restart",
        "previous": {"auth_sha256": hashlib.sha256(old_auth.read_bytes()).hexdigest() if old_auth.exists() else None,
                     "domain_sha256": hashlib.sha256(old_domain.read_bytes()).hexdigest() if old_domain.exists() else None,
                     "expires_at": previous_expiry, "token_sha256": previous_auth.get("token_sha256") if previous_auth else None,
                     "domain": previous_domain},
        "next": {"auth": auth, "domain": trusted}, "journal_replaced": False})
    for filename, value in (("domain.json", trusted), ("auth.json", auth)):
        path = directory / filename
        if (previous_domain if filename == "domain.json" else previous_auth) != value:
            path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
            path.chmod(0o600)
    return receipt


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    config = configuration(args.config)
    token = candidate_token()
    if len(token) < 32:
        raise ValueError("候选MCP令牌至少32字符。")
    root = Path(__file__).resolve().parents[2]
    directory = (Path(os.environ["STL_MCP_CONFIG"]).resolve().parent
        if os.environ.get("STL_CANDIDATE") == "mac-intelligence-20261117" and os.environ.get("STL_MCP_CONFIG")
        else root / ".local/stl-mcp/candidate-server")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    endpoint = urlsplit(config["mcp_url"])
    trusted = trusted_domain(config)
    os.environ.update(STL_MCP_BACKEND="django", STL_MCP_CONFIG=str(directory / "domain.json"),
        STL_MCP_HTTP_AUTH_FILE=str(directory / "auth.json"))
    os.environ.setdefault("STL_MCP_STATE_DIR", str(directory / "journal"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    sys.path.insert(0, str(root / "api"))
    import django
    django.setup()
    from django.conf import settings
    expected_db = os.environ.get("STL_CANDIDATE_DB_NAME") or ("stl_candidate" if os.environ.get("STL_CANDIDATE") == "mac-intelligence-20261117" else None)
    if (not getattr(settings, "MAC_INTELLIGENCE_ENABLED", False) or not expected_db
            or str(settings.DATABASES["default"]["NAME"]) != expected_db):
        raise ValueError("MCP候选只能使用显式指定的隔离数据库。")
    prepare_configuration(directory, trusted, token, endpoint.netloc)
    from public_server import create_app
    import uvicorn
    uvicorn.run(create_app(), host=endpoint.hostname, port=endpoint.port, workers=1,
                proxy_headers=False, access_log=False)


if __name__ == "__main__":
    main()
