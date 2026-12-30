"""Upgrade only the existing Mac public MCP Python files from STL 23129e4."""
import argparse
import hashlib
import http.client
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path.home() / ".local/share/stl/native-lan-20261122"
SERVICE = "com.winston.stl.public.mcp"
LIVE = ROOT / "private/assistant-release-20261129/mcp"
PACKAGE = Path(__file__).resolve().parents[2] / "tools/stl_mcp"
HOST = "books.winstonmo.com"

# Git 23129e4e7d312ee3ebd79fec1bf3897639a819ae, with checkout line endings normalized.
BASE = {
    "bridge.py": "8b4ece25e015a0192e906c49fa56b932f8081669b158ec198715556f4c33be51",
    "domain.py": "7495781d4c8d17212a29afc88c67db6c66c12c11752dee94b3af38f4faec915d",
    "server.py": "01cd80b8a4f04fbfcb91d9ff8bdaf597c8fb07c11df447d7db93e1ed9ae8b4b5",
    "book_workspace.py": None, "book_targets.py": None, "curation_pages.py": None,
}
FIXED = {
    "public_server.py": "57aab13251bdc221c08c4b0b2e5773ad4922ff8c6635ce2b5535a74344e5670a",
    "strict_tool_arguments.py": "a25243ea155fb797a4ed6bbb368692564b70ff67b8c8d15f20d9e0782aa97d7f",
}
LAUNCHER = "236d6bd285ffa1387e0c5eed74587175b98eb8c8c1d77ef46c17e1aac4d6ca48"


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def read(path):
    require(not path.is_symlink() and (not path.exists() or path.is_file()), f"非普通文件 {path.name}")
    return path.read_bytes() if path.exists() else None


def digest(data):
    return None if data is None else hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def files(directory):
    return {name: read(directory / name) for name in BASE}


def verify_base(data):
    for name, value in BASE.items():
        require(digest(data[name]) == value, f"{name} 与基线 23129e4 不符，请核实部署版本或本机修改。")


def check_package(source, python=None):
    for name, value in FIXED.items():
        require(digest(read(LIVE / name)) == digest(read(PACKAGE / name)) == value, f"基础模块不匹配 {name}")
    for name, data in source.items():
        require(data, f"升级包缺少 {name}")
        compile(data, name, "exec")
    # No Django setup, service credentials, or network calls. Use the installed MCP SDK.
    probe = """
import asyncio, sys
sys.path.insert(0, sys.argv[1])
import server, domain, book_targets, book_workspace, curation_pages
names = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
if not {"stl_get_book_workspace", "stl_prepare_changes", "stl_save_drafts", "stl_prepare_uploads"} <= names:
    raise SystemExit("MCP 工具注册不完整")
"""
    subprocess.run([python or ROOT / "runtime/venv/bin/python", "-IB", "-c", probe, PACKAGE], timeout=45, check=True)


def job_pid(target):
    proc = subprocess.run(["/bin/launchctl", "print", target], capture_output=True, text=True, timeout=5)
    if proc.returncode:
        return None
    require(str(ROOT / "ops/public_mcp.py") in {v.strip() for v in proc.stdout.splitlines()}, "已加载的 MCP 启动程序与预期不同。")
    pid = re.search(r"^\s*pid = (\d+)$", proc.stdout, re.M)
    return int(pid[1]) if pid else 0


def target_job(*, allow_stopped=False):
    loaded = {}
    for domain in ("system", "gui/" + str(os.getuid())):
        name = domain + "/" + SERVICE
        pid = job_pid(name)
        if pid is not None:
            loaded[name] = pid
    require(len(loaded) == 1 and (allow_stopped or all(loaded.values())), "请先核实公网 MCP 的启动域与运行状态。")
    return next(iter(loaded))


def check_http():
    for client in (http.client.HTTPConnection("127.0.0.1", 58983, timeout=4),
                   http.client.HTTPSConnection(HOST, timeout=8)):
        try:
            client.request("GET", "/mcp", headers={"Host": HOST})
            require(client.getresponse().status == 401, f"{client.host} 匿名访问 MCP 未返回 401。")
        finally:
            client.close()


def restart(target):
    old = job_pid(target)
    command = ["/bin/launchctl", "kickstart", "-k", target]
    if target.startswith("system/"):
        command = ["/usr/bin/sudo", "-n", *command]
    subprocess.run(command, timeout=60, check=True)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        time.sleep(2)
        pid = job_pid(target)
        if pid and pid != old:
            try:
                check_http()
                return
            except (OSError, http.client.HTTPException, RuntimeError):
                continue
    raise RuntimeError("MCP 重启检查失败。")


def replace(directory, before, after, changed):
    for name, data in after.items():
        path = directory / name
        current = read(path)
        if current == data:
            continue
        require(current == before[name], f"{name} 已被其他程序修改，停止覆盖。")
        if data is None:
            path.unlink()
        else:
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
                temp.write(data)
            try:
                if current is not None:
                    os.chmod(temp.name, path.stat().st_mode & 0o777)
                os.replace(temp.name, path)
            finally:
                Path(temp.name).unlink(missing_ok=True)
        changed[name] = before[name]


def switch(directory, before, after, activate):
    changed = {}
    restarting = False
    try:
        replace(directory, before, after, changed)
        require(files(directory) == after, "切换文件校验失败。")
        restarting = True
        activate()
    except BaseException:
        print("更新失败，正在恢复切换前的 MCP 文件。", file=sys.stderr)
        replace(directory, after, changed, {})
        if restarting:
            activate()
        print("已恢复本次替换的文件。", file=sys.stderr)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--apply", action="store_true")
    actions.add_argument("--rollback", metavar="BACKUP_NAME")
    args = parser.parse_args()
    require(sys.platform == "darwin" and os.getuid() != 0, "请用 Mac 书库运行账户执行，不能用 root。")
    import fcntl
    launcher = ROOT / "ops/public_mcp.py"
    require(digest(read(launcher)) == LAUNCHER, "公网 MCP 启动文件与预期不同。")
    require(LIVE.is_dir() and LIVE.resolve() == LIVE and LIVE.stat().st_uid == os.getuid(), "部署目录不匹配。")
    with launcher.open("rb") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        target = target_job(allow_stopped=bool(args.rollback))
        current, source = files(LIVE), files(PACKAGE)
        if args.rollback:
            require(re.fullmatch(r"book-mcp-[a-z0-9_]+", args.rollback), "请仅填写备份目录名。")
            backup = ROOT / "private" / args.rollback
            require(backup.is_dir() and not backup.is_symlink(), "找不到原备份。")
            desired = files(backup)
            verify_base(desired)
            require(current == source, "线上文件与本次升级包不同，停止回退。")
        else:
            verify_base(current)
            desired = source
            check_package(source)
            check_http()
            print(f"已核对 {target}、代码、工具注册和匿名鉴权。", flush=True)
        if not (args.apply or args.rollback):
            print("仅预检，未替换文件或重启进程。")
            return
        if target.startswith("system/"):
            subprocess.run(["/usr/bin/sudo", "-n", "-v"], check=True, timeout=10)
        if args.apply:
            backup = Path(tempfile.mkdtemp(prefix="book-mcp-", dir=ROOT / "private"))
            for name, data in current.items():
                if data is not None:
                    (backup / name).write_bytes(data)
            require(files(backup) == current, "代码备份校验失败。")
            print("回退目录名", backup.name, flush=True)
        switch(LIVE, current, desired, lambda: restart(target))
        print("MCP 已切换，新进程的本机与公网匿名鉴权通过。请用已授权客户端复查工具及书目读取。")


if __name__ == "__main__":
    main()
