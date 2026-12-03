#!/usr/bin/env python3
"""Restore the withheld phenotype prose from locally fetched sources.

Reads the released extraction records (``data/public_multilocus_v2/extraction``),
whose ``phenotype_text_verbatim`` was replaced by a pointer encoding, and
writes complete records to ``--out`` by decoding each encoding against the
fetched full text, table rendering and supplements (``--corpus``).  Every
restored text is checked against the sha256 of the original; a record is
written only if all of its patients restore exactly.

Each restored record is then compared with the original record as a whole:
by canonical-JSON sha256 always, and byte-for-byte where the original
serialization is known (prose_strip_manifest.json).

The restored text stays on your machine.  Do not commit it: it is publisher
material, and most of it is not licensed for redistribution.

Usage, from the repository root::

    python3 scripts/rehydrate_prose.py --corpus work/literature/data/public_multilocus_v2 \
        --out work/literature/data/public_multilocus_v2/extraction
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
from prose_locator import decode, load_parts  # noqa: E402

RELEASED = REPO / "data" / "public_multilocus_v2"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def serialize(record: dict, fmt: dict | None) -> str:
    if fmt is None:
        return json.dumps(record, indent=2, ensure_ascii=False) + "\n"
    text = json.dumps(record, indent=fmt["indent"], ensure_ascii=fmt["ensure_ascii"])
    return text + ("\n" if fmt["trailing_newline"] else "")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--corpus", required=True, type=pathlib.Path,
                        help="directory holding fulltext/, tables_txt/ and supplements/")
    parser.add_argument("--out", required=True, type=pathlib.Path)
    parser.add_argument("--released", default=RELEASED, type=pathlib.Path)
    args = parser.parse_args()
    out = args.out.resolve()
    if out == (REPO / "data").resolve() or (REPO / "data").resolve() in out.parents:
        raise SystemExit("refusing to write restored prose under data/: it must never be committed")
    manifest = json.loads((args.released / "prose_strip_manifest.json").read_text(encoding="utf-8"))["files"]

    out.mkdir(parents=True, exist_ok=True)
    summary = {"records": 0, "restored": 0, "byte_identical": 0, "canonical_identical": 0, "failed": []}
    for path in sorted((args.released / "extraction").glob("PMC*.json")):
        summary["records"] += 1
        record = json.loads(path.read_text(encoding="utf-8"))
        pmcid = record.get("pmcid") or path.stem
        parts = load_parts(pmcid, args.corpus)
        failed = False
        for patient in record.get("patients") or []:
            encoding = patient.pop("phenotype_text_encoding", None)
            if encoding is None:
                continue
            text = decode(encoding, parts)
            if text is None:
                failed = True
                break
            patient["phenotype_text_verbatim"] = text
        if failed:
            summary["failed"].append(pmcid)
            continue
        entry = manifest[f"public_multilocus_v2/extraction/{path.name}"]
        text = serialize(record, entry.get("json_format_before"))
        canonical = sha256_text(json.dumps(record, sort_keys=True, ensure_ascii=False))
        if canonical != entry["canonical_json_sha256_before"]:
            summary["failed"].append(pmcid)
            continue
        (out / path.name).write_text(text, encoding="utf-8")
        summary["restored"] += 1
        summary["canonical_identical"] += 1
        summary["byte_identical"] += sha256_text(text) == entry["sha256_before"]

    print(json.dumps(summary, indent=2))
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
