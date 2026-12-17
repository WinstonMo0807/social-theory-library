"""Build the owner-scoped launchd jobs. Run without sudo, after backing up the login agents."""
import base64
import getpass
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys

from stl_boot_health import PREFIX, ROLES, root

OWNER = getpass.getuser()
AGENTS = Path.home() / "Library/LaunchAgents"
SYSTEM = Path("/Library/LaunchDaemons")
PYTHON = root / "runtime/venv/bin/python"
HEALTH = PREFIX + "boot-health"
AWAKE = PREFIX + "boot-awake"
SHELL = "/bin/sh"
ENV = dict(HOME=str(Path.home()), USER=OWNER, LOGNAME=OWNER,
           PATH="/usr/bin:/bin:/usr/sbin:/sbin", LANG="en_US.UTF-8", PYTHONDONTWRITEBYTECODE="1")


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def build(backup):
    jobs = {}
    for role in ROLES:
        label = PREFIX + role
        filename = label + ".plist"
        orig = (backup / "agents" / filename).read_bytes()
        require((AGENTS / filename).read_bytes() == orig, "agent changed: " + label)
        data = plistlib.loads(orig)
        require(data["Label"] == label and data["RunAtLoad"] and not data.get("EnvironmentVariables"), label)
        # The public launcher runs in the deployed venv, not a GUI toolchain shim.
        if role.startswith("public-candidate."):
            require(data["ProgramArguments"][0] == "/usr/bin/python3", label)
            data["ProgramArguments"][0] = str(PYTHON)
        require(os.access(data["ProgramArguments"][0], os.X_OK), label)
        data["KeepAlive"] = True
        data["ExitTimeOut"] = 90 if role in ("native-lan.postgres", "native-lan.redis") else 40
        jobs[label] = data

    boot = subprocess.check_output(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"], text=True).strip()
    jobs[HEALTH] = dict(Label=HEALTH, RunAtLoad=True, StartInterval=180, ProcessType="Background",
                        ProgramArguments=[str(PYTHON), "-B", str(root / "ops/stl_boot_health.py"), "--handover", boot])
    jobs[AWAKE] = dict(Label=AWAKE, RunAtLoad=True, KeepAlive=True, ThrottleInterval=30,
                       ProgramArguments=["/usr/bin/caffeinate", "-is"])
    for name, data in jobs.items():
        data.update(UserName=OWNER, GroupName="staff", Umask=0o077, EnvironmentVariables=ENV)
        data.setdefault("WorkingDirectory", str(root))
        require(Path(data["WorkingDirectory"]).is_dir(), name)
        # launchd opens no log path in a user-writable directory as root.
        # Redirection happens after the privilege drop, before exec.
        if "StandardErrorPath" in data:
            out, err = data.pop("StandardOutPath"), data.pop("StandardErrorPath")
            require(all(Path(p).parent.is_dir() and Path(p).is_relative_to(root) for p in (out, err)), name)
            data["ProgramArguments"] = [SHELL, "-c", 'out=$1; err=$2; shift 2; exec "$@" >>"$out" 2>>"$err"',
                                        name, out, err, *data["ProgramArguments"]]
        target = backup / "daemons" / (name + ".plist")
        target.write_bytes(plistlib.dumps(data, fmt=plistlib.FMT_BINARY))
        subprocess.run(["/usr/bin/plutil", "-lint", "-s", target], check=True)
    return jobs


def privileged(script):
    # No script or executable in the user's home is run as root. The privileged
    # payload only installs the checked plist bytes and registers the new jobs.
    payload = "set -eu\numask 077\n" + script
    literal = json.dumps(payload, ensure_ascii=False)
    osa = 'with timeout of 240 seconds\n do shell script ' + literal + ' with prompt "Install STL system services and startup checks" with administrator privileges\nend timeout\n'
    run = subprocess.run(["/usr/bin/osascript", "-"], input=osa, capture_output=True, text=True)
    if run.returncode:
        print("macOS authorization or installation failed:",run.stderr[-300:])
        raise SystemExit(1)
    print(run.stdout.strip())


def install(backup, jobs):
    script = ["cd /Library/LaunchDaemons", "work=$(/usr/bin/mktemp -d /private/tmp/stl-install.XXXXXXXX)",
              """trap '/bin/rm -f "$work/"*.plist; /bin/rmdir "$work"' EXIT"""]
    for name in jobs:
        f = name + ".plist"
        local = backup / "daemons" / f
        require(not (SYSTEM / f).exists(), "already installed: " + f)
        require(plistlib.loads(local.read_bytes())["UserName"] == OWNER, "unexpected user")
        encoded = base64.b64encode(local.read_bytes()).decode("ascii")
        script.extend([f"test ! -e {f} && test ! -L {f} || exit 22",
                       f'printf %s {encoded} | /usr/bin/base64 -D > "$work/{f}"',
                       f'/usr/bin/plutil -lint -s "$work/{f}"'])
    # Do not start a second database, worker or tunnel in the install session.
    script.append('for p in "$work/"*.plist; do /usr/bin/install -o root -g wheel -m 644 "$p" .; done')
    for name in (AWAKE, HEALTH):
        script.append(f"/bin/launchctl bootstrap system /Library/LaunchDaemons/{name}.plist")
    script.append("echo installed")
    privileged("\n".join(script))
    for name in jobs:
        f = name + ".plist"
        require((SYSTEM / f).read_bytes() == (backup / "daemons" / f).read_bytes(), "verification: " + f)
    # Separate finalization allows checking the live system-domain probe first.


def retire(backup):
    targets = []
    for role in ROLES:
        fname = PREFIX + role + ".plist"
        dest = SYSTEM / fname
        require(dest.stat().st_uid == 0 and dest.read_bytes() == (backup / "daemons" / fname).read_bytes(), fname)
        require((AGENTS / fname).read_bytes() == (backup / "agents" / fname).read_bytes(), fname)
        targets.append(fname)
    old = backup / "retired"
    old.mkdir(exist_ok=False)
    for f in targets:
        (AGENTS / f).rename(old / f)
    print("Login agents archived for next boot:", len(targets))


def rollback(backup):
    # Restore the login configuration for the next boot. Never start overlapping copies.
    import hashlib
    import shutil
    script = ["cd /Library/LaunchDaemons"]
    for role in ROLES + ["boot-health", "boot-awake"]:
        f = PREFIX + role + ".plist"
        if (SYSTEM / f).exists():
            digest = hashlib.sha256((backup / "daemons" / f).read_bytes()).hexdigest()
            script.append(f'test "$(/usr/bin/shasum -a 256 {f} | /usr/bin/cut -d" " -f1)" = {digest}')
    for role in ROLES:
        f = PREFIX + role + ".plist"
        orig = backup / "agents" / f
        require(not (AGENTS / f).exists() or (AGENTS / f).read_bytes() == orig.read_bytes(), f)
    for role in ROLES + ["boot-health", "boot-awake"]:
        f = PREFIX + role + ".plist"
        if (SYSTEM / f).exists():
            script.append(f"/bin/rm {f}")
    privileged("\n".join(script))
    for role in ROLES:
        f = PREFIX + role + ".plist"
        if not (AGENTS / f).exists():
            shutil.copy2(backup / "agents" / f, AGENTS / f)
    print("Original login items restored for next boot.")


if __name__ == "__main__":
    os.umask(0o077)
    require(os.getuid() != 0 and root.owner() == OWNER, "run as the STL owner")
    action, path = sys.argv[1:]
    backup = Path(path).resolve()
    if action == "prepare":
        jobs = build(backup)
        print("Prepared", len(jobs), "jobs")
    elif action == "install":
        install(backup, build(backup))
    elif action == "retire":
        retire(backup)
    elif action == "rollback":
        rollback(backup)
    else:
        raise SystemExit("expected prepare, install, retire or rollback")
