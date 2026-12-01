#!/usr/bin/env python3
"""Run loopback-only UDP relays for Mac cloudflared replicas using local proxy providers."""

import argparse
import ipaddress
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import threading

import yaml


def local_config(settings):
    providers = {}
    proxies = []
    tunnels = []
    ports = set()
    for item in settings["routes"]:
        provider = Path(item["provider"])
        if provider not in providers:
            providers[provider] = yaml.safe_load(provider.read_text())["proxies"]
        matches = [node for node in providers[provider] if node["name"] == item["proxy"]]
        if len(matches) != 1 or matches[0]["type"] != "ss":
            raise ValueError("The configured local proxy is unavailable")
        target = ipaddress.IPv4Address(item["edge"])
        networks = (ipaddress.IPv4Network("198.41.192.0/24"), ipaddress.IPv4Network("198.41.200.0/24"))
        if not any(target in network for network in networks):
            raise ValueError("The remote address must belong to a configured Cloudflare Tunnel range")
        port = int(item["local_port"])
        version = int(item["udp_over_tcp_version"])
        if port in ports or not 1024 <= port <= 65535 or version not in (1, 2):
            raise ValueError("Invalid relay port or UDP-over-TCP version")
        ports.add(port)
        alias = f"stl-{port}"
        proxies.append({**matches[0], "name": alias, "udp": True,
                        "udp-over-tcp": True, "udp-over-tcp-version": version})
        tunnels.append({"network": ["udp"], "address": f"[::1]:{port}",
                        "target": f"{target}:7844", "proxy": alias})
    if not tunnels:
        raise ValueError("Configure at least one route")
    return {"mode": "rule", "log-level": "silent", "allow-lan": False,
            "proxies": proxies, "tunnels": tunnels, "rules": ["MATCH,DIRECT"]}


def run(path, check_only):
    os.umask(0o077)
    settings = json.loads(path.read_text())
    sources = {Path(item["provider"]) for item in settings["routes"]}
    config = local_config(settings)
    revisions = {source: source.stat().st_mtime_ns for source in sources}
    if check_only:
        return
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    with tempfile.TemporaryDirectory(prefix="stl-cloudflare-") as directory:
        config_path = Path(directory) / "relay.yaml"
        while not stop.is_set():
            config_path.write_text(yaml.safe_dump(config, allow_unicode=True))
            proxy = subprocess.Popen([settings["mihomo"], "-d", directory, "-f", str(config_path)],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                while not stop.wait(5):
                    if proxy.poll() is not None:
                        raise RuntimeError("Local relay stopped")
                    try:
                        current = {source: source.stat().st_mtime_ns for source in sources}
                        if current == revisions:
                            continue
                        updated = local_config(settings)
                        revisions = current
                    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError):
                        continue
                    if updated != config:
                        config = updated
                        break
            finally:
                if proxy.poll() is None:
                    proxy.terminate()
                    try:
                        proxy.wait(5)
                    except subprocess.TimeoutExpired:
                        proxy.kill()
                        proxy.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("settings", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        run(args.settings, args.check)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, yaml.YAMLError) as error:
        # Provider parsing errors may contain credentials from the input line.
        raise SystemExit(f"STL relay could not start ({type(error).__name__}).") from None
