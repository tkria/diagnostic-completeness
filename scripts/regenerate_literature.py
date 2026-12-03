#!/usr/bin/env python3
"""Regenerate the literature cohort from public sources and compare it with the release.

Runs the original curation scripts, unchanged in logic, in a working copy
(``work/literature`` by default), then compares every output with the frozen
release.  Nothing under data/ is written.

    1  fetch       Europe PMC full texts and supplementary zips
                   (fetch_public_multilocus_v2.py); --corpus-from copies an
                   existing local corpus instead
    2  tables      table renderings for the sources that had them
    3  unpack      supplements_x/ from the zips
    4  rehydrate   restore the withheld phenotype prose (rehydrate_prose.py)
    5  verify      the anti-fabrication gate (verify_extraction_verbatim.py)
    6  assemble    inclusion contract, HPO mapping, tiers, dedup -> 109 released
    7  finalize    candidate_sources.csv
    8  freeze      the 81-case primary and 46-case strict cohorts
    9  join        truth join against the frozen truth-normalization table
   10  validate    source-fidelity validation -> 62 / 11 / 8

Phenotype *extraction* is not re-run: the released extraction records are
the input.  ``make extract`` re-runs extraction with an LLM and produces a new
cohort version instead.

Comparison rules: a file whose prose was stripped must match the sha256 it
had before stripping; every other file must match byte-for-byte, except
generation timestamps and commit hashes, which are compared with those
fields removed.

Usage::

    python3 scripts/regenerate_literature.py
    python3 scripts/regenerate_literature.py --corpus-from DIR --json
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data"
SCRIPTS = REPO / "scripts"
V2 = "data/public_multilocus_v2"
EVAL = "data/public_multilocus_natural_eval_v1"
VOLATILE_KEY = re.compile(r"(utc|timestamp|git_sha|generated)", re.I)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run(work: Path, script: str, *args: str, env: dict | None = None, check: bool = True) -> int:
    print(f"\n$ {script} {' '.join(args)}", flush=True)
    completed = subprocess.run([sys.executable, str(SCRIPTS / script), *args], cwd=work,
                               env={**os.environ, **(env or {})})
    if check and completed.returncode != 0:
        raise SystemExit(f"{script} exited {completed.returncode}")
    return completed.returncode


def prepare(work: Path, upstream: Path, corpus_from: Path | None) -> None:
    for folder in (V2, EVAL, "data/reference", "data/raw/rescue"):
        (work / folder).mkdir(parents=True, exist_ok=True)
    obo = upstream / "hpo" / "hp.obo"
    if not obo.exists():
        raise SystemExit(f"missing {obo}; run `make fetch` first")
    shutil.copyfile(obo, work / "data/raw/rescue/hp.obo")
    for path in (DATA / "reference").glob("*"):
        shutil.copyfile(path, work / "data/reference" / path.name)
    for name in ("search_hits.csv", "screening_triage.csv", "source_selection.csv"):
        shutil.copyfile(DATA / "public_multilocus_v2" / name, work / V2 / name)
    for name in ("truth_normalization_natural81.csv", "truth_normalization_natural81.freeze.json"):
        shutil.copyfile(DATA / "public_multilocus_natural_eval_v1" / name, work / EVAL / name)
    if corpus_from is not None:
        for folder in ("fulltext", "supplements"):
            target = work / V2 / folder
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(corpus_from / folder, target)


def referenced_blocks(pmcid: str) -> set[str]:
    """Full-text paragraph IDs the released encodings of one source point into."""
    path = DATA / "public_multilocus_v2" / "extraction" / f"{pmcid}.json"
    if not path.exists():
        return set()
    blocks = set()
    for patient in json.loads(path.read_text(encoding="utf-8")).get("patients") or []:
        blocks.update(part for part in patient["phenotype_text_encoding"]["parts"]
                      if part.startswith("fulltext_block:"))
    return blocks


def reconcile_fulltexts(work: Path) -> list[str]:
    """Where the fetched full text is not the frozen file, try NCBI PMC too.

    Europe PMC re-renders articles from time to time, and some of the frozen
    copies came from NCBI PMC in the first place.  Keep the frozen-identical
    copy if either service has it; otherwise the one that contains every
    paragraph the released encodings point into.
    """
    sys.path.insert(0, str(SCRIPTS))
    from prose_locator import fulltext_parts  # noqa: E402

    layout = json.loads((DATA / "public_multilocus_v2" / "corpus_layout.json").read_text(encoding="utf-8"))["sha256"]
    notes = []
    for name, digest in sorted(layout.items()):
        if not name.startswith("fulltext/"):
            continue
        path = work / V2 / name
        if path.exists() and sha256_bytes(path.read_bytes()) == digest:
            continue
        pmcid = Path(name).stem
        url = ("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
               f"?db=pmc&id={pmcid.removeprefix('PMC')}&retmode=xml")
        try:
            with urllib.request.urlopen(urllib.request.Request(
                    url, headers={"User-Agent": "multilocus-benchmark-datasets/1.0"}), timeout=120) as response:
                ncbi = response.read()
        except OSError as error:
            notes.append(f"{name}: NCBI PMC fetch failed ({type(error).__name__})")
            continue
        needed = referenced_blocks(pmcid)

        def covers(data: bytes) -> bool:
            return needed <= {part for part, _ in fulltext_parts(data.decode("utf-8", "replace"))}

        current = path.read_bytes() if path.exists() else b""
        if sha256_bytes(ncbi) == digest:
            path.write_bytes(ncbi)
            notes.append(f"{name}: frozen copy recovered from NCBI PMC")
        elif current and covers(current):
            notes.append(f"{name}: re-rendered upstream; fetched copy holds every referenced paragraph")
        elif covers(ncbi):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(ncbi)
            notes.append(f"{name}: re-rendered upstream; NCBI PMC copy holds every referenced paragraph")
        else:
            notes.append(f"{name}: re-rendered upstream, some referenced paragraphs changed; "
                         "restoration will look for them at shifted positions")
        time.sleep(0.4)
    return notes


def corpus_drift(work: Path) -> list[str]:
    """Fetched files whose sha256 differs from the frozen corpus record."""
    layout = json.loads((DATA / "public_multilocus_v2" / "corpus_layout.json").read_text(encoding="utf-8"))
    drift = []
    for name, digest in sorted(layout["sha256"].items()):
        if name.startswith("tables_txt/"):
            continue
        path = work / V2 / name
        if not path.exists():
            drift.append(f"{name}: missing")
        elif sha256_bytes(path.read_bytes()) != digest:
            drift.append(f"{name}: sha256 differs")
    return drift


def strip_volatile(value, volatile_files: frozenset = frozenset()):
    """Drop timestamp and commit fields, and the recorded hash of any file
    that itself differs only in those fields."""
    if isinstance(value, dict):
        return {k: strip_volatile(v, volatile_files) for k, v in value.items()
                if not VOLATILE_KEY.search(k) and k not in volatile_files}
    if isinstance(value, list):
        return [strip_volatile(v, volatile_files) for v in value]
    return value


def comparable(path: Path, volatile_files: frozenset = frozenset()) -> str:
    """File content with generation timestamps and commit hashes removed."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return json.dumps(strip_volatile(json.loads(text), volatile_files), sort_keys=True)
    if path.suffix == ".jsonl":
        return "\n".join(json.dumps(strip_volatile(json.loads(line), volatile_files), sort_keys=True)
                         for line in text.splitlines() if line.strip())
    if path.name == "hashes.txt":
        return "\n".join(line for line in text.splitlines() if not line.startswith("#"))
    return text


def compare(work: Path) -> list[dict]:
    manifest = json.loads((DATA / "public_multilocus_v2" / "prose_strip_manifest.json").read_text(encoding="utf-8"))
    stripped = manifest["files"]
    rows = []
    volatile_files: set[str] = set()
    targets = [
        *(f"public_multilocus_v2/{name}" for name in (
            "included_cases.jsonl", "excluded_cases.csv", "phenotype_mapping.csv", "source_provenance.csv",
            "verbatim_verification.csv", "quality_control.json", "candidate_sources.csv")),
        *(f"public_multilocus_natural_eval_v1/{name}" for name in (
            "cohort_primary81.jsonl", "cohort_strict46.jsonl", "primary81_manifest.csv", "strict46_manifest.csv",
            "inclusion_audit.csv", "cohort_selection.json", "frozen_primary81.jsonl", "frozen_strict46.jsonl",
            "truth_normalization_residuals.csv", "leakage_audit.json", "provenance.json")),
        *(f"natural_source_validation/{name}" for name in (
            "case_validation.tsv", "hpo_validation.tsv", "manual_review_queue.tsv", "summary.md")),
    ]
    for name in targets:
        produced = work / ("reports/natural_source_validation/" + name.split("/", 1)[1]
                           if name.startswith("natural_source_validation/") else "data/" + name)
        released = DATA / name
        if not produced.exists():
            rows.append({"file": name, "pass": False, "how": "not produced"})
            continue
        if name in stripped:
            ok = sha256_bytes(produced.read_bytes()) == stripped[name]["sha256_before"]
            rows.append({"file": name, "pass": ok, "how": "sha256 before prose strip"})
        elif produced.read_bytes() == released.read_bytes():
            rows.append({"file": name, "pass": True, "how": "byte-identical"})
        else:
            ok = comparable(produced, frozenset(volatile_files)) == comparable(released, frozenset(volatile_files))
            rows.append({"file": name, "pass": ok, "how": "identical except timestamps/commit"})
            if ok:
                volatile_files.add(produced.name)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--work", default=str(REPO / "work" / "literature"))
    parser.add_argument("--upstream-dir", default=str(REPO / "upstream"))
    parser.add_argument("--corpus-from", type=Path, default=None,
                        help="copy fulltext/ and supplements/ from this directory instead of fetching")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    work = Path(args.work).resolve()
    if work == DATA.resolve() or DATA.resolve() in work.parents:
        raise SystemExit("refusing to work under data/")

    prepare(work, Path(args.upstream_dir), args.corpus_from)
    reconciled: list[str] = []
    if args.corpus_from is None:
        run(work, "fetch_public_multilocus_v2.py")
        # Files the frozen retrieval has but this fetch did not get are
        # usually transient failures; the fetch skips what it already has,
        # so a second pass retries only those.
        if any(line.endswith("missing") for line in corpus_drift(work)):
            run(work, "fetch_public_multilocus_v2.py")
        reconciled = reconcile_fulltexts(work)
    # Keep exactly the frozen file set: a source the curation could not
    # retrieve must stay absent, or the verbatim gate would read extra text.
    frozen = json.loads((DATA / "public_multilocus_v2" / "corpus_layout.json").read_text(encoding="utf-8"))["sha256"]
    for folder in ("fulltext", "supplements"):
        for path in sorted((work / V2 / folder).glob("*")):
            if f"{folder}/{path.name}" not in frozen:
                reconciled.append(f"{folder}/{path.name}: not in the frozen retrieval; set aside")
                path.unlink()
    drift = corpus_drift(work)
    layout = json.loads((DATA / "public_multilocus_v2" / "corpus_layout.json").read_text(encoding="utf-8"))
    run(work, "dump_tables_public_multilocus_v2.py", *layout["tables_txt_pmcids"])
    run(work, "unpack_supplements.py")
    extraction = work / V2 / "extraction"
    run(work, "rehydrate_prose.py", "--corpus", str(work / V2), "--out", str(extraction), check=False)
    shutil.copyfile(DATA / "public_multilocus_v2" / "extraction" / "CASE_PROTOCOL.md", extraction / "CASE_PROTOCOL.md")
    # The frozen run had 4 FAIL fragments (their patients are excluded), so the
    # gate's non-zero exit is expected; its CSV is compared below instead.
    run(work, "verify_extraction_verbatim.py", check=False)
    first = json.loads((DATA / "public_multilocus_v2" / "included_cases.jsonl").read_text(encoding="utf-8").splitlines()[0])
    run(work, "assemble_public_multilocus_v2.py",
        env={"MLB_CURATION_TIMESTAMP": first["curation_timestamp_utc"]})
    run(work, "finalize_public_multilocus_v2.py")
    selection = json.loads((DATA / "public_multilocus_natural_eval_v1" / "cohort_selection.json").read_text(encoding="utf-8"))
    pinned = {"MLB_ROOT": str(work), "MLB_GIT_SHA": selection.get("git_sha", "regenerated"),
              "NATURAL_SOURCE_FIDELITY_OUT_ROOT": str(work)}
    run(work, "freeze_public_multilocus_natural_eval_v1.py", env=pinned)
    run(work, "assemble_public_multilocus_natural_eval_v1.py", env=pinned)
    run(work, "build_natural_source_validation.py", env=pinned)

    rows = compare(work)
    failures = [row for row in rows if not row["pass"]]
    if args.json:
        print(json.dumps({"reconciled": reconciled, "corpus_drift": drift, "files": rows}, indent=2))
    else:
        print("\nFull-text reconciliation:", len(reconciled))
        for line in reconciled:
            print("    -", line)
        print("\nCorpus files differing from the frozen retrieval:", len(drift))
        for line in drift:
            print("    -", line)
        width = max(len(row["file"]) for row in rows)
        print()
        for row in rows:
            print(f"{row['file']:<{width}}  {'PASS' if row['pass'] else 'FAIL'}  ({row['how']})")
    print("\nLITERATURE_REGENERATION_" + ("FAIL" if failures else "PASS"))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
