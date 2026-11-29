"""Read-only frontend byte audit; no build, browser or application calls."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess


def main():
    root = Path(__file__).resolve().parents[1]
    baseline = json.loads((root / "docs/stl4/MAC_INTELLIGENCE_BASELINE_20261117.json").read_text())
    tracked = set(subprocess.check_output(["git", "-C", str(root), "ls-files", "web"], text=True).splitlines())
    expected = baseline["web_files"]
    changed = [key for key, value in expected.items()
               if not (root / key).is_file() or sha256((root / key).read_bytes()).hexdigest() != value]
    added = sorted(tracked - set(expected))
    print(json.dumps({"contract_version": baseline["contract_version"], "checked_files": len(expected),
        "changed_or_missing": changed, "added_tracked": added}, ensure_ascii=False))
    return int(bool(changed or added))


if __name__ == "__main__":
    raise SystemExit(main())
