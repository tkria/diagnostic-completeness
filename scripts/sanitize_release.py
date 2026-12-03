#!/usr/bin/env python3
"""Release gate: fail if anything that must not be published is in the tree.

Checks every tracked text file (or, outside git, every file not under
work/, upstream/ or .git/) for:

  * machine-specific absolute home paths;
  * API-key and cloud-credential patterns, and the private cloud-profile
    alias used for the original model runs;
  * any extra identifying strings listed one per line in the file named by
    ``--identifiers`` (kept outside the repository, e.g. author names before
    a double-blind review ends).

And checks the released literature data for withheld publisher prose:

  * every extraction record's ``phenotype_text_verbatim`` is null and carries
    a pointer encoding instead;
  * every ``original_phenotype_text`` is a withheld record;
  * the stripped columns hold only ``sha256:`` markers;
  * no full text, supplement or table rendering is present under data/.

Patterns are assembled from parts so this file never matches itself.

Usage::

    python3 scripts/sanitize_release.py --check [--identifiers FILE]
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SELF = Path(__file__).resolve()
SKIP_DIRS = {"work", "upstream", ".git", "__pycache__", ".venv"}

PATTERNS = {
    "absolute home path": re.compile("/" + "Users" + r"/[A-Za-z0-9._-]+|/" + "home" + r"/[a-z][a-z0-9_-]+/"),
    "Anthropic API key": re.compile("sk-" + "ant-" + r"[A-Za-z0-9_-]{10,}"),
    "OpenAI API key": re.compile("sk-" + r"(?:proj-)?[A-Za-z0-9]{20,}"),
    "AWS access key": re.compile("AK" + "IA" + r"[0-9A-Z]{16}"),
    "private cloud-profile alias": re.compile("Translational" + "Intelligence", re.I),
}
STRIPPED_COLUMNS = {
    "data/public_multilocus_v2/phenotype_mapping.csv": ("original_phrase", "source_clause"),
    "data/public_multilocus_v2/verbatim_verification.csv": ("fragment_preview",),
    "data/natural_source_validation/hpo_validation.tsv": ("source_phrase",),
    "data/natural_source_validation/manual_review_queue.tsv": ("source_evidence",),
}
FORBIDDEN_DATA_DIRS = ("fulltext", "supplements", "supplements_x", "tables_txt", "search_raw")
MARKER = re.compile(r"^(sha256:[0-9a-f]{64})?$")


def candidate_files() -> list[Path]:
    try:
        listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                                cwd=REPO, capture_output=True, text=True, check=True).stdout.splitlines()
        paths = [REPO / name for name in listed]
    except (OSError, subprocess.CalledProcessError):
        paths = [path for path in REPO.rglob("*") if path.is_file()]
    return [path for path in paths
            if path.is_file() and not SKIP_DIRS & set(path.relative_to(REPO).parts) and path.resolve() != SELF]


def scan_text(paths: list[Path], identifiers: list[str]) -> list[str]:
    problems = []
    extra = [(f"identifier {i + 1}", re.compile(re.escape(value), re.I)) for i, value in enumerate(identifiers)]
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for label, pattern in [*PATTERNS.items(), *extra]:
            match = pattern.search(text)
            if match:
                line = text.count("\n", 0, match.start()) + 1
                problems.append(f"{path.relative_to(REPO)}:{line}: {label}")
    return problems


def scan_prose() -> list[str]:
    problems = []
    v2 = REPO / "data" / "public_multilocus_v2"
    for path in sorted((v2 / "extraction").glob("PMC*.json")):
        for patient in json.loads(path.read_text(encoding="utf-8")).get("patients") or []:
            if patient.get("phenotype_text_verbatim") is not None or "phenotype_text_encoding" not in patient:
                problems.append(f"{path.relative_to(REPO)}: phenotype text not withheld")
    for line in (v2 / "included_cases.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if not (isinstance(row["original_phenotype_text"], dict) and row["original_phenotype_text"].get("withheld")):
            problems.append(f"included_cases.jsonl {row['case_id']}: original_phenotype_text not withheld")
    for name, columns in STRIPPED_COLUMNS.items():
        path = REPO / name
        delimiter = "\t" if path.suffix == ".tsv" else ","
        with path.open(encoding="utf-8", newline="") as handle:
            for number, row in enumerate(csv.DictReader(handle, delimiter=delimiter), start=2):
                for column in columns:
                    if not MARKER.match(row[column] or ""):
                        problems.append(f"{name}:{number}: {column} holds text, not a sha256 marker")
    for folder in FORBIDDEN_DATA_DIRS:
        for found in (REPO / "data").rglob(folder):
            if found.is_dir():
                problems.append(f"{found.relative_to(REPO)}: publisher material must not be under data/")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="report and exit non-zero on any finding (default)")
    parser.add_argument("--identifiers", type=Path, help="file of extra identifying strings, one per line")
    args = parser.parse_args()
    identifiers = []
    if args.identifiers:
        identifiers = [line.strip() for line in args.identifiers.read_text(encoding="utf-8").splitlines()
                       if line.strip() and not line.startswith("#")]
    problems = scan_text(candidate_files(), identifiers) + scan_prose()
    for problem in problems:
        print(problem)
    print(f"\n{len(problems)} finding(s)")
    print("SANITIZE_CHECK_" + ("FAIL" if problems else "PASS"))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
