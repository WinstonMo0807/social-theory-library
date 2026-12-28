"""Reproduce the isolated type overlay. No modification to the upstream repository."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

UPSTREAM = "71c32af9273482e0dad013d0e3bea2f4d719516c"
FILES = ("edition.go", "edition_test.go")


def overlay(checkout, directory):
    repo = checkout.resolve(strict=True)
    dest = directory.resolve(strict=True)
    if directory.is_symlink() or dest.stat().st_mode & 0o077 or dest.is_relative_to(repo):
        raise ValueError("use a private output directory outside the source")
    def git(*args):
        return subprocess.check_output(["git","-C",str(repo),*args], text=True).strip()
    if git("rev-parse","HEAD") != UPSTREAM or git("status","--porcelain"):
        raise ValueError("expected a clean, pinned upstream")
    root = Path(__file__).resolve().parent
    replacements = {str(repo/"internal/types"/("stl_"+name)):str(root/name) for name in FILES}
    if any(Path(k).exists() or Path(k).is_symlink() for k in replacements):
        raise ValueError("upstream name collision")
    with (dest/"overlay.json").open("x") as f:
        json.dump({"Replace":replacements},f)
    return {name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in FILES}


if __name__=="__main__":
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument("checkout",type=Path)
    parser.add_argument("directory",type=Path)
    args=parser.parse_args()
    print(overlay(args.checkout,args.directory))
