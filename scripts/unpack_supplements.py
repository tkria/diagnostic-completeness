#!/usr/bin/env python3
"""Unpack the fetched supplementary-files zips into supplements_x/.

The anti-fabrication gate (verify_extraction_verbatim.py) reads
``supplements_x/<PMCID>/`` in addition to the zips themselves.  In the
original curation that directory was unpacked by hand; this script does the
same deterministically:

  * every zip member is written under ``supplements_x/<PMCID>/``;
  * a member that is itself a zip is unpacked in place, recursively;
  * an OpenDocument file (.ods/.odt/.odp) is additionally expanded into
    ``<stem>_x/`` next to it, because the gate reads its content.xml but not
    the OpenDocument container.

Usage, from the working root::

    unpack_supplements.py [PMCID ...]      # default: every fetched zip
"""
from __future__ import annotations

import io
import pathlib
import sys
import zipfile

ROOT = pathlib.Path("data/public_multilocus_v2")
SUPPL = ROOT / "supplements"
OUT = ROOT / "supplements_x"
OPENDOCUMENT = (".ods", ".odt", ".odp")


def safe_path(base: pathlib.Path, member: str) -> pathlib.Path | None:
    target = (base / member).resolve()
    return target if base.resolve() in target.parents else None


def unpack(data: bytes, dest: pathlib.Path, depth: int = 0) -> int:
    written = 0
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return 0
    with archive:
        for member in sorted(archive.namelist()):
            if member.endswith("/"):
                continue
            target = safe_path(dest, member)
            if target is None:
                continue
            body = archive.read(member)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
            written += 1
            suffix = target.suffix.lower()
            if suffix == ".zip" and depth < 3:
                written += unpack(body, target.parent, depth + 1)
            elif suffix in OPENDOCUMENT and depth < 3:
                written += unpack(body, target.parent / f"{target.stem}_x", depth + 1)
    return written


def main() -> int:
    wanted = set(sys.argv[1:])
    total = 0
    for archive in sorted(SUPPL.glob("*_suppl.zip")):
        pmcid = archive.name.split("_")[0]
        if wanted and pmcid not in wanted:
            continue
        if archive.stat().st_size <= 500:
            continue
        count = unpack(archive.read_bytes(), OUT / pmcid)
        total += count
        print(f"{pmcid}: {count} files")
    print(f"-> {OUT} ({total} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
