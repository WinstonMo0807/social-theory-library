"""Build a standalone macOS window that integrates with this Mac's STL runtime."""

import argparse
from pathlib import Path
import os
import plistlib
import shutil
import subprocess
import tempfile
import tarfile
import sys
from urllib.parse import urlsplit
import json

src = Path(__file__).resolve().parent
root = src.parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("output", type=Path)
parser.add_argument(
    "--records-dir",
    type=Path,
    help="Prepare dated reports in this Mac runtime’s private data directory.",
)
args = parser.parse_args()
app = args.output.resolve()
if app.exists():
    raise SystemExit("目标已存在，请另选输出目录。")
app.parent.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(dir=app.parent) as directory:
    tmp = Path(directory)
    bundle = tmp / app.name
    contents = bundle / "Contents"
    bin_dir, resources = contents / "MacOS", contents / "Resources"
    bin_dir.mkdir(parents=True)
    resources.mkdir()
    # Bundle the backend revision matched to this client. Runtime data and credentials stay on the Mac.
    base = "2338088b9116c68737b1836c9f0fd2cc865021c0"
    packages = ("accounts", "catalog", "common", "config", "distribution", "ingestion", "reading")
    archive = tmp / "backend.tar"
    subprocess.run(
        ["git", "archive", "--format=tar", "-o", str(archive), base, "--",
         *(f"api/{package}" for package in packages),
         "web/public/brand/stl-symbol-20261027.svg"],
        cwd=root, check=True,
    )
    mark = tmp / "LibraryMark.svg"
    with tarfile.open(archive) as files:
        for item in files:
            if not item.isfile():
                continue
            if item.name.endswith(".svg") and item.name.startswith("web/"):
                destination = mark
            elif item.name.endswith(".py"):
                destination = resources / item.name
            else:
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(files.extractfile(item).read())
    api = resources / "api"
    for package in packages:
        for source in (src / "api" / package).rglob("*.py"):
            destination = api / source.relative_to(src / "api")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
    shutil.copy2(api / "catalog/services/operations_host.py", resources)
    shutil.copy2(root / "api/distribution/intelligent_budget.py", resources / "ops_meter.py")
    shutil.copy2(root / "api/distribution/intelligent_monitor.py", resources)
    for filename in ("host.py", "bridge.py", "monitor.py"):
        shutil.copy2(src / filename, resources)
    plist = dict(
        CFBundleIdentifier="com.winston.stl.operations.mac",
        CFBundleName="书库运行台",
        CFBundleDisplayName="书库运行台",
        CFBundleExecutable="STLOperations",
        CFBundlePackageType="APPL",
        CFBundleShortVersionString="1.5",
        CFBundleVersion="6",
        CFBundleDevelopmentRegion="zh_CN",
        CFBundleLocalizations=["zh_CN"],
        CFBundleIconFile="Operations",
        LSMinimumSystemVersion="14.0",
        NSHighResolutionCapable=True,
        NSPrincipalClass="NSApplication",
        LSApplicationCategoryType="public.app-category.utilities",
    )
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist))
    cmd = [
        "xcrun",
        "swiftc",
        "-swift-version",
        "5",
        "-target",
        os.uname().machine + "-apple-macos14.0",
        "-O",
        "-whole-module-optimization",
    ]
    subprocess.run(
        cmd
        + [str(f) for f in sorted((src / "Sources").glob("*.swift"))]
        + ["-o", str(bin_dir / "STLOperations")],
        check=True,
    )
    shutil.copy2(mark, resources / "LibraryMark.svg")
    (resources / "LibraryMarkNight.svg").write_text(
        mark.read_text().replace('color="#242424"', 'color="#eee9df"')
    )
    png = tmp / "icon.png"
    subprocess.run(["swift", str(src / "Icon.swift"), str(png), str(mark)], check=True)
    icons = tmp / "Operations.iconset"
    icons.mkdir()
    for side in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            n = str(side * scale)
            name = f"icon_{side}x{side}" + ("@2x" if scale == 2 else "") + ".png"
            subprocess.run(
                ["sips", "-z", n, n, str(png), "--out", str(icons / name)],
                check=True,
                stdout=subprocess.DEVNULL,
            )
    subprocess.run(
        [
            "iconutil",
            "-c",
            "icns",
            str(icons),
            "-o",
            str(resources / "Operations.icns"),
        ],
        check=True,
    )
    subprocess.run(
        [
            "codesign",
            "--force",
            "--sign",
            "-",
            "--identifier",
            plist["CFBundleIdentifier"],
            str(bundle),
        ],
        check=True,
    )
    subprocess.run(["codesign", "--verify", "--strict", str(bundle)], check=True)
    bundle.rename(app)
if args.records_dir:
    # Keep local evidence outside both the signed bundle and macOS-protected Documents.
    sys.path.insert(0, str(src / "api"))
    from catalog.services.operations_report_files import REPORTS

    records = args.records_dir.expanduser()
    records.mkdir(parents=True, exist_ok=True, mode=0o700)

    def install_record(name, content):
        with tempfile.NamedTemporaryFile(dir=records, delete=False) as f:
            f.write(content)
        os.replace(f.name, records / name)

    for _, filename, _ in REPORTS.values():
        path = root.parent.parent / "audit" / (filename + ".json")
        if path.is_file():
            install_record(path.name, path.read_bytes())
    trial = root.parent / "social-theory-library-index-recovery/.runtime/services/candidate-58.env"
    if trial.exists():
        url = next(
            (
                s.partition("=")[2].strip().strip(chr(34) + chr(39))
                for s in trial.read_text().splitlines()
                if s.startswith("DATABASE_URL=")
            ),
            "",
        )
        u = urlsplit(url)
        if (
            u.scheme in {"postgres", "postgresql"}
            and u.hostname in {"localhost", "127.0.0.1", "::1"}
            and u.path == "/stl_candidate_58"
            and not u.query
        ):
            # The recovered cluster holds the current subscriptions. The original worktree instance is older.
            directory = (
                records.parent / "private/pre-intelligence-deploy-20261128/candidate-58-recovery/data"
            )
            if (directory / "postmaster.opts").is_file() and u.username:
                import shlex

                args = shlex.split((directory / "postmaster.opts").read_text())
                port = int(args[args.index("-p") + 1])
                install_record(
                    "candidate.json",
                    json.dumps(
                        {"role": u.username, "port": port, "directory": str(directory.resolve())}
                    ).encode(),
                )
print(app)
