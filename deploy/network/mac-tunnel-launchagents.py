#!/usr/bin/env python3
"""Write recovery copies of the Mac tunnel LaunchAgents to an explicit output folder."""

import argparse
import json
import os
from pathlib import Path
import plistlib
import re


def launchagents(runtime, token_file):
    prefix = "com.winston.stl.mac-regional-tunnel"
    private_dir = runtime / "private/mac-regional-tunnel"
    settings = private_dir / "relay.json"
    commands = {"relay": [str(runtime / "runtime/venv/bin/python"),
                          str(runtime / "ops/mac-tunnel-relay.py"), str(settings)]}
    ports = set()
    for route in json.loads(settings.read_text())["routes"]:
        name = route["name"]
        port = int(route["metrics_port"])
        if (not re.fullmatch(r"[a-z0-9-]+", name) or name in commands
                or not 1024 <= port <= 65535 or port in ports):
            raise ValueError("Each replica needs a distinct name and local metrics port")
        ports.add(port)
        commands[name] = [
            str(runtime / "bin/cloudflared"), "tunnel", "--no-autoupdate", "--no-prechecks",
            "--loglevel", "info", "--metrics", f"127.0.0.1:{port}",
            "--protocol", "quic", "--ha-connections", "1",
            "--edge", f"[::1]:{int(route['local_port'])}", "run", "--token-file", str(token_file),
        ]
    for name, command in commands.items():
        label = f"{prefix}.{name}"
        log = str(private_dir / f"{label}.log")
        yield label, {
            "Label": label, "ProgramArguments": command, "WorkingDirectory": str(private_dir),
            "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 8,
            "ProcessType": "Background", "StandardOutPath": log, "StandardErrorPath": log,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    args.output.mkdir(parents=True, exist_ok=True)
    for label, config in launchagents(args.runtime.resolve(), args.token_file.resolve()):
        path = args.output / f"{label}.plist"
        with path.open("xb") as handle:
            plistlib.dump(config, handle)
