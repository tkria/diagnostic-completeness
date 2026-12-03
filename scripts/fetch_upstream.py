#!/usr/bin/env python3
"""Download the pinned upstream inputs listed in upstream.lock.json.

Files land in ``upstream/`` (gitignored).  A file already present with the
right sha256 is not downloaded again; a download whose sha256 differs from
the lock is deleted and the script fails.  Nothing here is redistributed by
this repository.

Standard library only.

Usage::

    python3 scripts/fetch_upstream.py [--upstream-dir DIR] [--check]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LOCK = REPO / "upstream.lock.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_suffix(dest.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "multilocus-benchmark-datasets/1.0"})
    with urllib.request.urlopen(request, timeout=300) as response, partial.open("wb") as handle:
        while chunk := response.read(1 << 20):
            handle.write(chunk)
    partial.replace(dest)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--upstream-dir", default=str(REPO / "upstream"))
    parser.add_argument("--check", action="store_true", help="verify only; download nothing")
    args = parser.parse_args()
    root = Path(args.upstream_dir)
    failures = 0
    for item in json.loads(LOCK.read_text(encoding="utf-8"))["files"]:
        dest = root / item["path"]
        if dest.exists() and sha256(dest) == item["sha256"]:
            print(f"ok       {item['path']}")
            continue
        if args.check:
            print(f"MISSING  {item['path']}" if not dest.exists() else f"MISMATCH {item['path']}")
            failures += 1
            continue
        print(f"fetching {item['path']} <- {item['url']}", flush=True)
        download(item["url"], dest)
        if sha256(dest) != item["sha256"]:
            dest.unlink()
            print(f"MISMATCH {item['path']}: upstream no longer serves the pinned bytes", file=sys.stderr)
            failures += 1
        else:
            print(f"ok       {item['path']}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
