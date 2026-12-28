"""Run locally, with stdout redirected to a private file. Never sample document text."""
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps/stl-operations-macos/api/catalog/services"))
import operations_host as host


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("count", type=int, choices=range(1, 181), metavar="1..180")
    args = parser.parse_args()
    previous = {}
    for _ in range(args.count):
        current = host.sample(previous)
        previous = current
        print(json.dumps(dict(at=int(time.time()), metrics=host.public_metrics(current),
                              services=host.processes())), flush=True)
        time.sleep(2)


if __name__ == "__main__":
    main()
