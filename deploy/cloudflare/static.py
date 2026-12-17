"""Prepare only public fingerprinted resources from the actual release. No SSR or private configuration."""
import argparse
from pathlib import Path
import re
import shutil


def prepare(client, output):
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    base = client.resolve(strict=True)
    files = []
    for entry in (base / "assets").rglob("*"):
        if entry.parent != base / "assets" or not entry.name.startswith(("admin-", "curation-", "workflow-")):
            continue
        if not entry.is_file() or not re.search(r"[-.][a-zA-Z0-9_-]{8,}\.(js|css|woff2?|webp|avif|png|jpg|svg|mjs)$", entry.name):
            continue
        if entry.resolve() != entry or entry.stat().st_size > 25 * 1024**2:
            raise ValueError("invalid asset")
        rel = entry.relative_to(base)
        if not re.fullmatch(r"assets/[\w/.-]+", rel.as_posix()) or any(p.startswith(".") for p in rel.parts):
            raise ValueError("unsafe asset path")
        target = output / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(entry, target)
        files.append(entry)
    if not 0 < len(files) < 19995:
        raise ValueError("static release outside free limits")
    (output / "_headers").write_text("/assets/*\n  Cache-Control: public, max-age=31536000, immutable\n  X-Content-Type-Options: nosniff\n")
    shutil.copyfile(Path(__file__).with_name("public.html"), output / "stl-public-snapshot.html")
    print(len(files), "versioned assets", sum(f.stat().st_size for f in files), "bytes")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("client", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    prepare(args.client, args.output)
