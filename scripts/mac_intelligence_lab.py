#!/usr/bin/env python3
"""Isolated, explicit acceptance environment. Never uses production volumes.

prepare writes private configuration; up starts only the three named lab
services; exec runs a command with that configuration; stop preserves data.
Image identities are the already present local PostgreSQL/Redis/Meili images.
No production configuration, network membership or service is changed.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess

ROOT = Path(__file__).resolve().parents[1]
HOME_DIR = Path.home()
STATE = HOME_DIR / ".local/share/stl/mac-intelligence-20261117/lab"
SHARED = HOME_DIR / ".local/share/stl/shared/mac-intelligence-20261117"
LIMA = HOME_DIR / ".local/share/stl/engine/lima/bin/limactl"
LABEL = "org.stl.candidate=mac-intelligence-20261117"
NETWORK = "stl-mac-intelligence-20261117"


def child_environment(candidate):
    env = {**os.environ, **candidate}
    # HTTPX turns the host's ::1/128 entry into the invalid URL [::1/128].
    # That exact /128 is equivalent to ::1; normalize only this child.
    for key in ("NO_PROXY", "no_proxy"):
        if key in env:
            env[key] = ",".join("::1" if item.strip() == "::1/128" else item
                                for item in env[key].split(","))
    return env


SERVICES = {
    "postgres": {"image": "sha256:7e7dbab8d3b431a20793a6d99cb5a6bc84e44914309917f1bf5589a7568cdefd",
                 "port": "15433:5432", "memory": "384m", "volume": "/var/lib/postgresql/data",
                 "args": ["postgres", "-c", "shared_buffers=64MB", "-c", "max_connections=30"]},
    "redis": {"image": "sha256:4ab05801a605362b921756ce9dff4893add29c678076fe49a72d8cc3278806c6",
              "port": "16380:6379", "memory": "96m", "volume": "/data",
              "args": ["redis-server", "--appendonly", "yes", "--maxmemory", "64mb", "--maxmemory-policy", "noeviction"]},
    "meili": {"image": "sha256:50248b1452c87bb5393c9b53d947ca1d5d86a17321bc373526b48a9e21e28f73",
              "port": "17701:7700", "memory": "1g", "volume": "/meili_data", "args": []},
}


def private_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("x", encoding="utf-8") as out:
        os.chmod(path, 0o600)
        json.dump(value, out, ensure_ascii=False, indent=2)


def prepare():
    if (STATE / "env.json").exists():
        return
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    SHARED.mkdir(parents=True, exist_ok=True, mode=0o700)
    password, search_key, native_key, mcp_key = (secrets.token_hex(24) for _ in range(4))
    env = {
        "DATABASE_URL": f"postgresql://stl_candidate:{password}@127.0.0.1:15433/stl_candidate",
        "DJANGO_SECRET_KEY": secrets.token_hex(40), "DJANGO_DEBUG": "true", "PUBLIC_DEPLOYMENT_MODE": "false",
        "DJANGO_SETTINGS_MODULE": "config.settings", "DJANGO_ALLOWED_HOSTS": "127.0.0.1,localhost,testserver",
        "CELERY_BROKER_URL": "redis://127.0.0.1:16380/0", "CELERY_RESULT_BACKEND": "redis://127.0.0.1:16380/1",
        "CACHE_URL": "redis://127.0.0.1:16380/2", "MEILISEARCH_URL": "http://127.0.0.1:17701",
        "MEILISEARCH_MASTER_KEY": search_key, "NAS_LIBRARY_ROOT": str(STATE / "media"),
        "NAS_INCOMING_ROOT": str(STATE / "media/incoming"), "EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
        "MAC_INTELLIGENCE_ENABLED": "true", "INTELLIGENCE_EXECUTION": "local", "INTELLIGENCE_CONTEXT_TOKENS": "65536",
        "DISCOVERY_ENABLED": "true", "DISCOVERY_INFERENCE_URL": "http://127.0.0.1:8093",
        "DISCOVERY_INFERENCE_ALLOWED_HOSTS": "127.0.0.1", "STL_NATIVE_API_KEY": native_key,
        "STL_CANDIDATE_MODEL_TOKEN": native_key, "STL_CANDIDATE_MCP_TOKEN": mcp_key,
        "STL_MCP_BACKEND": "django", "STL_MCP_STATE_DIR": str(STATE / "mcp-journal"),
        "STL_MCP_CONFIG": str(STATE / "mcp-config.json"), "STL_MCP_HTTP_AUTH_FILE": str(STATE / "mcp-auth.json"),
        "STL_CANDIDATE": "mac-intelligence-20261117",
    }
    private_json(STATE / "env.json", env)
    import hashlib
    private_json(STATE / "mcp-auth.json", {"token_sha256": hashlib.sha256(mcp_key.encode()).hexdigest(),
        "persistent": True, "expires_at": None, "allowed_hosts": ["127.0.0.1:18932"], "allowed_origins": []})
    for service, values in {"postgres": {"POSTGRES_DB": "stl_candidate", "POSTGRES_USER": "stl_candidate", "POSTGRES_PASSWORD": password},
                            "redis": {}, "meili": {"MEILI_MASTER_KEY": search_key, "MEILI_NO_ANALYTICS": "true",
                                                     "MEILI_MAX_INDEXING_MEMORY": "128Mb", "MEILI_MAX_INDEXING_THREADS": "1"}}.items():
        path = SHARED / (service + ".env")
        with path.open("x", encoding="utf-8") as out:
            os.chmod(path, 0o600)
            out.write("".join(f"{key}={value}\n" for key, value in values.items()))


def docker(*args, check=True):
    return subprocess.run([str(LIMA), "shell", "stl", "sudo", "docker", *args],
                          check=check, capture_output=True, text=True)


def owned(kind, name):
    result = docker(kind, "inspect", name, check=False)
    if result.returncode:
        return False
    value = json.loads(result.stdout)[0]
    labels = value.get("Config", value).get("Labels") or {}
    if labels.get("org.stl.candidate") != "mac-intelligence-20261117":
        raise RuntimeError("Name occupied by a resource outside this lab: " + name)
    return True


def up():
    prepare()
    if not owned("network", NETWORK):
        docker("network", "create", "--label", LABEL, NETWORK)
    for service, value in SERVICES.items():
        name = NETWORK + "-" + service
        if owned("container", name):
            docker("start", name)
            continue
        volume = name + "-data"
        if not owned("volume", volume):
            docker("volume", "create", "--label", LABEL, volume)
        docker("run", "-d", "--name", name, "--label", LABEL, "--network", NETWORK,
               "--memory", value["memory"], "--cpus", "0.75", "--pids-limit", "128",
               "--security-opt", "no-new-privileges:true", "--publish", "127.0.0.1:" + value["port"],
               "--env-file", str(SHARED / (service + ".env")), "--mount", f"type=volume,src={volume},dst={value['volume']}",
               value["image"], *value["args"])
    # Lima does not automatically forward these guest-loopback Docker ports.
    # A dedicated SSH control socket forwards only this lab, never global routes.
    tunnel = ["ssh", "-F", str(HOME_DIR / ".lima/stl/ssh.config"),
              "-o", "ControlPath=" + str(STATE / "tunnel.sock")]
    if subprocess.run([*tunnel, "-O", "check", "lima-stl"], capture_output=True).returncode:
        forwards = [arg for port in (15433, 16380, 17701) for arg in ("-L", f"127.0.0.1:{port}:127.0.0.1:{port}")]
        subprocess.run([*tunnel, "-o", "ControlMaster=yes", "-o", "ControlPersist=no",
                        "-o", "ExitOnForwardFailure=yes", "-f", "-N", *forwards, "lima-stl"], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "up", "stop", "exec"])
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare()
        print("Private candidate environment prepared at", STATE)
    elif args.action == "up":
        up()
        print("Isolated candidate services started; no production resources attached.")
    elif args.action == "stop":
        for service in SERVICES:
            name = NETWORK + "-" + service
            if owned("container", name):
                docker("stop", name)
        subprocess.run(["ssh", "-F", str(HOME_DIR / ".lima/stl/ssh.config"), "-o",
            "ControlPath=" + str(STATE / "tunnel.sock"), "-O", "exit", "lima-stl"], capture_output=True)
        print("Candidate services stopped; data retained.")
    else:
        if not args.command:
            parser.error("exec requires a command")
        env = json.loads((STATE / "env.json").read_text())
        if env.get("STL_CANDIDATE") != "mac-intelligence-20261117" or "@127.0.0.1:15433/stl_candidate" not in env["DATABASE_URL"]:
            raise RuntimeError("Candidate database identity mismatch")
        os.execvpe(args.command[0], args.command, child_environment(env))


if __name__ == "__main__":
    main()
