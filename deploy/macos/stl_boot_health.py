"""Boot verification for the native STL release. Do not log tokens, queries or file paths."""
from datetime import datetime
import json
import os
import re
import ssl
import subprocess
import sys
import time

import httpx
import psycopg
import redis

from service import root, webenv, origin
from stl_storage import VOLUMES, missing

REPORTS = root / "operations-records/boot-health"
PREFIX = "com.winston.stl."
ROLES = (["native-lan." + v for v in
          "api beat-lan edge index inference ingestion mcp ocr postgres preview proxy query r2-staging redis search searxng tls web worker".split()]
         + ["public-candidate.api", "public-candidate.web", "public-candidate.edge", "public.mcp",
            "mac-public-tunnel", "mac-regional-tunnel.relay", "mac-regional-tunnel.hk-a", "mac-regional-tunnel.hk-b"])
PUBLIC = "https://books.winstonmo.com"
CA = root / "services/lan-ca.crt"
READERS = {"reader": "", "public_reader": "public_"}


class LogoutFailed(Exception):
    pass


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def healthy_jobs(domain):
    failed = []
    for role in ROLES:
        proc = subprocess.run(["/bin/launchctl", "print", domain + "/" + PREFIX + role],
                              capture_output=True, text=True, timeout=4)
        if proc.returncode or not re.search(r"^\s*state = running$", proc.stdout, re.M):
            failed.append(role)
    return failed


def verify(value):
    if not value:
        raise ValueError("check failed")


def broker():
    conn = redis.Redis.from_url(webenv()["CELERY_BROKER_URL"], socket_timeout=4, socket_connect_timeout=4)
    verify(conn.ping() and not conn.info("persistence")["loading"])
    return sum(x["cmd"] == "brpop" and x["db"] == "3" for x in conn.client_list())


def storage():
    verify(not missing(root))
    for volume in VOLUMES:
        with os.scandir(root / "storage" / volume) as entries:
            next(entries, None)


def status(function):
    try:
        function()
        return "ok"
    except httpx.HTTPStatusError as exc:
        return f"HTTP{exc.response.status_code}"
    except Exception as exc:
        return type(exc).__name__


def read_asset(client, asset, page, phrase):
    def read_pdf():
        with client.stream("GET", f"/api/distribution/assets/{asset}/file/",
                           headers={"Range": "bytes=0-4095", "Accept-Encoding": "identity",
                                    "Cache-Control": "no-cache"}) as pdf:
            pdf.raise_for_status()
            verify(re.fullmatch(r"bytes 0-4095/[0-9]+", pdf.headers.get("Content-Range", "")))
            data = next(pdf.iter_bytes(4096), b"")
            verify(pdf.status_code == 206 and len(data) == 4096 and data.startswith(b"%PDF-"))

    def find_page():
        search = client.get(f"/api/catalog/assets/{asset}/search/", params={"q": phrase})
        search.raise_for_status()
        verify(any(m["page_index"] == page for m in search.json()["matches"]))

    return {"pdf": status(read_pdf), "in_book_search": status(find_page)}


def reader(public=False):
    # A deterministic published asset, chosen from the current edition revisions.
    with psycopg.connect(webenv()["DATABASE_URL"], connect_timeout=4,
                         options="-c default_transaction_read_only=on -c statement_timeout=5000") as db:
        rows = db.execute("""
            SELECT a.id, p.index, p.text FROM catalog_edition e
            JOIN catalog_catalogpublicationrevision cr ON cr.id=e.active_catalog_revision_id
            JOIN catalog_documentrevision dr ON dr.id=cr.document_revision_id
            JOIN catalog_asset a ON a.id=dr.asset_id
            JOIN catalog_page p ON p.asset_id=a.id AND p.index BETWEEN 30 AND 40
            WHERE e.state='published' AND a.kind='normalized' AND a.status='ready'
            AND a.access_status IN ('registered','public','inherit')
            ORDER BY (e.id='3cc2bb74-c078-4b62-bece-024119ac4b4f') DESC,
                     e.id, abs(p.index-36) LIMIT 32""").fetchall()
    asset, page, phrase = next((asset, page, match[0]) for asset, page, text in rows
                               if (match := re.search(r"[一-鿿]{9,14}", text)))
    user = json.loads((root / "private/stl-fixed-test-accounts.json").read_text())["reader"]
    verify(user["username"] == "stl-test-reader")
    host = PUBLIC if public else origin
    with httpx.Client(base_url=host, trust_env=False, timeout=12,
                      verify=True if public else ssl.create_default_context(cafile=CA),
                      headers={"Origin": host, "Referer": host + "/"}) as client:
        login = "/api/auth/login/"
        client.get(login).raise_for_status()
        csrf = next(v for k, v in client.cookies.items() if "csrf" in k.lower())
        auth = client.post(login, headers={"X-CSRFToken": csrf}, json={
            "email": user["username"], "password": user["password"], "remember_me": False})
        auth.raise_for_status()
        tokens = auth.json()
        if tokens.get("access"):
            client.headers["Authorization"] = "Bearer " + tokens["access"]

        def logout():
            # Login rotates CSRF. End only the session created for this check.
            current = next(v for k, v in client.cookies.items() if "csrf" in k.lower())
            payload = {"refresh": tokens["refresh"]} if tokens.get("refresh") else {}
            result = client.post("/api/auth/logout/", headers={"X-CSRFToken": current}, json=payload)
            verify(result.status_code == 204)

        try:
            details = read_asset(client, asset, page, phrase)
        finally:
            closed = status(logout)
        return details, closed


def models():
    with httpx.Client(timeout=45, trust_env=False) as client:
        verify(client.get("http://127.0.0.1:58912/ready?deep=true").json()["runtime_verified"])
        prefix = "http://127.0.0.1:58911/"
        models = client.get(prefix + "health").json()["models"]
        verify({v["model"] for v in models.values()} == {
            "intfloat/multilingual-e5-small", "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"})
        query = "社会制度"
        vectors = client.post(prefix + "embed", json={"kind":"query","texts":[query]}).json()
        verify(len(vectors["vectors"][0]) == 384)
        ranked = client.post(prefix + "rerank", json={"query":query,"documents":["社会制度","地理"]}).json()
        verify(len(ranked["results"]) == 2)


def reader_keys(name):
    return (READERS[name] + "pdf", READERS[name] + "in_book_search")


def child(name, timeout):
    # Bound checks even if NFS or a model stops responding.
    p = subprocess.run([sys.executable, "-B", __file__, name], timeout=timeout,
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if p.returncode not in (0, 1):
        return {name: "ChildFailed"}
    details = json.loads(p.stdout)
    keys = {name, *reader_keys(name)} if name in READERS else {name}
    verify(set(details) == keys and all(re.fullmatch(r"[a-zA-Z0-9_]{1,48}", v) for v in details.values()))
    verify((p.returncode == 0) == all(v == "ok" for v in details.values()))
    return details


def child_results(name, timeout):
    try:
        return child(name, timeout)
    except Exception as exc:
        return {name: type(exc).__name__}


def run_child(name):
    results = {}

    def run():
        if name in READERS:
            details, closed = reader(public=name == "public_reader")
            results.update({READERS[name] + k: v for k, v in details.items()})
            if closed != "ok":
                raise LogoutFailed()
            verify(all(results[key] == "ok" for key in reader_keys(name)))
        else:
            {"storage": storage, "models": models}[name]()

    results[name] = status(run)
    if name in READERS:
        for key in reader_keys(name):
            results.setdefault(key, "pending")
    print(json.dumps(results))
    return int(results[name] != "ok")


def check_boot_features(report, results):
    for name, prereqs, limit in [("reader", ["lan", "mounts"], 50),
                                  ("public_reader", ["public", "mounts"], 60),
                                  ("models", ["ocr", "inference"], 110)]:
        if name in report.get("verified_at", {}):
            results[name] = "ok"
        elif all(results[k] == "ok" for k in prereqs) and time.time() >= report.get("retry_after", {}).get(name, 0):
            details = child_results(name, limit)
            results.update(details)
            if name in READERS:
                report[name + "_attempt"] = {"at": now(), **details}
            if results[name] == "ok":
                report.setdefault("verified_at", {})[name] = now()
                report.get("retry_after", {}).pop(name, None)
            else:
                report.setdefault("retry_after", {})[name] = time.time() + 900
        else:
            results[name] = "pending"
        if name in READERS:
            for key in reader_keys(name):
                results.setdefault(key, "ok" if results[name] == "ok" else "pending")


def before_login(report):
    # Once the desktop has been observed, logout must not relabel cached tests.
    if report.get("console_login") or os.stat("/dev/console").st_uid != 0:
        report["console_login_seen"] = True
    return report["domain"] == "system" and not report.get("console_login_seen", False)


def probe(report, domain):
    results = {}
    report["checks"] = results
    report["domain"] = domain
    if report.get("console_login"):
        report["console_login_seen"] = True
    report["console_login"] = os.stat("/dev/console").st_uid != 0
    report["checked_at"] = now()

    def check(key, function):
        results[key] = status(function)

    def jobs():
        report["missing_jobs"] = healthy_jobs(domain)
        verify(not report["missing_jobs"])

    def queue():
        report["idle_consumers"] = broker()
        verify(report["idle_consumers"] > 0)

    def api(client, host):
        response = client.get(host + "/api/ready/")
        verify(response.status_code == 200 and response.json()["database"] and response.json()["pending_migrations"] == 0)
        verify(client.get(host + "/").status_code == 200)
        verify(client.get(host + "/mcp").status_code == 401)

    def local(port, path, key=None):
        r = client.get(f"http://127.0.0.1:{port}/{path}")
        r.raise_for_status()
        verify(r.status_code == 200)
        if key:
            verify(r.json()[key])

    def preview():
        with httpx.Client(transport=httpx.HTTPTransport(uds=str(root / "run/preview.sock")), timeout=5) as unix:
            verify(unix.get("http://localhost/health").json()["ready"])

    check("services", jobs)
    check("mounts", lambda: verify(not missing(root)))
    if results["mounts"] == "ok":
        results["nas"] = child_results("storage", 15)["storage"]
    else:
        results["nas"] = "pending"
    check("redis", queue)
    check("preview", preview)
    with httpx.Client(trust_env=False, timeout=6) as client:
        check("search", lambda: local(58770, "health"))
        check("searxng", lambda: local(58913, "healthz"))
        check("ocr", lambda: local(58912, "health"))
        check("inference", lambda: local(58911, "health", "manifest_ready"))
        for label, port in [("la", 59475), ("hk-a", 59571), ("hk-b", 59572)]:
            check(label, lambda: local(port, "ready", "readyConnections"))
        check("public", lambda: api(client, PUBLIC))
    with httpx.Client(trust_env=False, timeout=6, verify=ssl.create_default_context(cafile=CA)) as lan:
        check("lan", lambda: api(lan, origin))
    # Exercise the fixed reader and baseline models once per boot. Rate-limit failed logins.
    check_boot_features(report, results)
    report["site_reachable"] = results["public"] == "ok"
    report["tunnels_up"] = [name for name in ("la", "hk-a", "hk-b") if results[name] == "ok"]
    report["ok"] = all(v == "ok" for v in results.values())
    report["state"] = "ok" if report["ok"] else ("degraded" if report["site_reachable"] else "unavailable")
    if not report["ok"]:
        report["last_failure"] = {"at": now(), "checks": [k for k, v in results.items() if v != "ok"]}
    report["core_ready"] = bool(report["tunnels_up"]) and all(
        v == "ok" for k, v in results.items() if k not in ("la", "hk-a", "hk-b"))
    without_desktop = before_login(report)
    report["before_login"] = without_desktop
    if report["core_ready"]:
        report.setdefault("first_core_ready_at", now())
        if without_desktop:
            report.setdefault("core_ready_without_desktop_at", now())
    if report["ok"]:
        report.setdefault("first_ready_at", now())
        if without_desktop:
            report.setdefault("all_ready_without_desktop_at", now())


def main():
    os.umask(0o077)
    if len(sys.argv) > 1 and sys.argv[1] in ("storage", *READERS, "models"):
        sys.exit(run_child(sys.argv[1]))
    boot = subprocess.check_output(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"], text=True).strip()
    REPORTS.mkdir(mode=0o700, exist_ok=True)
    path = REPORTS / (boot + ".json")
    domain = "gui/" + str(os.getuid()) if "--gui" in sys.argv else "system"
    if "--handover" in sys.argv and sys.argv[-1] == boot:
        domain = "gui/" + str(os.getuid())
    report = json.loads(path.read_text()) if path.exists() else {"boot_id":boot, "first_check":now()}
    if report.get("domain", domain) != domain:
        report = {"boot_id":boot, "first_check":now()}
    report["before_login"] = False
    try:
        probe(report, domain)
    except Exception as exc:
        report.update(ok=False, core_ready=False, state="probe_error", site_reachable=None, tunnels_up=[], checks={"probe":type(exc).__name__})
    report["finished_at"] = now()
    targets = [path, REPORTS / "latest.json"]
    if report["before_login"] and sys.argv[1:2] == ["--handover"]:
        targets.append(REPORTS / (boot + ".before-login.json"))
    for target in targets:
        temp = target.with_suffix(f".{os.getpid()}.tmp")
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        temp.replace(target)
    print(json.dumps(report, ensure_ascii=False))
    sys.exit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
