#!/usr/bin/env python3
"""Regenerate the synthetic benchmark from upstream and compare it with the release.

    1  candidates  370 source cases + 67,692-pair candidate pool from RareBench
                   and HPO 2026-06-23 (build_synthetic_candidates.py)
    2  match       re-solve the CP-SAT perfect matching on the frozen pool
                   (build_rbl370_dual185.py; needs the ``solver`` extra)
    3  mixed       the 555-case mixed-cardinality view (build_rbl370_dual185_mixed.py)

Comparison rules:

  * source_cases.csv must be byte-identical;
  * candidate_pairs.csv must have every non-score field identical, every tier
    identical, and every Resnik score within 1e-9 (the frozen pool was summed
    in set-iteration order; see build_synthetic_candidates.py);
  * the matching runs on the *frozen* pool, which is the canonical input, and
    its five data files must be byte-identical; manifests are compared with
    timestamps, paths and the reused-input hashes removed;
  * the mixed view must be byte-identical.

Without ortools, step 2 is skipped and reported as such, and step 3 runs on
the frozen pairs.

Usage::

    python3 scripts/regenerate_synthetic.py [--work DIR] [--upstream-dir DIR] [--json]
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data"
SCRIPTS = REPO / "scripts"
TOLERANCE = 1e-9


def run(script: str, *args: str) -> None:
    print(f"\n$ {script} {' '.join(args)}", flush=True)
    completed = subprocess.run([sys.executable, str(SCRIPTS / script), *args], cwd=REPO, env=os.environ)
    if completed.returncode != 0:
        raise SystemExit(f"{script} exited {completed.returncode}")


def compare_candidates(produced: Path, frozen: Path) -> list[dict]:
    rows = [{"file": "rarebench_lirical_dual100/source_cases.csv",
             "pass": (produced / "source_cases.csv").read_bytes() == (frozen / "source_cases.csv").read_bytes(),
             "how": "byte-identical"}]
    with (produced / "candidate_pairs.csv").open(encoding="utf-8", newline="") as handle:
        new = list(csv.DictReader(handle))
    with (frozen / "candidate_pairs.csv").open(encoding="utf-8", newline="") as handle:
        old = list(csv.DictReader(handle))
    score = "patient_profile_similarity_resnik_sbma"
    field_diffs = tier_diffs = byte_diffs = 0
    max_delta = 0.0
    for a, b in zip(new, old):
        for key in b:
            if key == score:
                byte_diffs += a[key] != b[key]
                max_delta = max(max_delta, abs(float(a[key]) - float(b[key])))
            elif key == "tier":
                tier_diffs += a[key] != b[key]
            elif a[key] != b[key]:
                field_diffs += 1
    ok = len(new) == len(old) and not field_diffs and not tier_diffs and max_delta <= TOLERANCE
    rows.append({"file": "rarebench_lirical_dual100/candidate_pairs.csv", "pass": ok,
                 "how": f"{len(new)} pairs; tiers identical; {byte_diffs} scores differ in the last digits, "
                        f"max |delta| {max_delta:.1e} <= {TOLERANCE:.0e}" if ok else
                        f"{field_diffs} field diffs, {tier_diffs} tier diffs, max |delta| {max_delta:.1e}"})
    return rows


def comparable_manifest(path: Path) -> dict:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    for key in ("frozen_utc", "build_command", "mixed_cardinality_view"):
        manifest.pop(key, None)
    manifest.get("source", {}).pop("reused_from", None)
    manifest.get("construction", {}).get("solver_meta", {}).pop("stage1_wall_seconds", None)
    manifest.get("construction", {}).get("solver_meta", {}).pop("stage2_wall_seconds", None)
    return manifest


def compare_dir(produced: Path, frozen: Path, label: str, names: list[str], manifest: bool) -> list[dict]:
    rows = [{"file": f"{label}/{name}", "pass": (produced / name).read_bytes() == (frozen / name).read_bytes(),
             "how": "byte-identical"} for name in names]
    if manifest:
        rows.append({"file": f"{label}/manifest.json",
                     "pass": comparable_manifest(produced / "manifest.json") == comparable_manifest(frozen / "manifest.json"),
                     "how": "identical except timestamps, paths and solver wall time"})
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--work", default=str(REPO / "work" / "synthetic"))
    parser.add_argument("--upstream-dir", default=str(REPO / "upstream"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    work = Path(args.work).resolve()
    if work == DATA.resolve() or DATA.resolve() in work.parents:
        raise SystemExit("refusing to work under data/")
    if work.exists() and any(work.iterdir()):
        raise SystemExit(f"{work} is not empty; remove it first (the builders refuse to overwrite)")

    rows: list[dict] = []
    run("build_synthetic_candidates.py", "--upstream-dir", args.upstream_dir, "--out", str(work / "candidates"))
    rows += compare_candidates(work / "candidates", DATA / "rarebench_lirical_dual100")

    frozen_pairs = DATA / "rbl370_dual185"
    if importlib.util.find_spec("ortools") is None:
        rows.append({"file": "rbl370_dual185 (CP-SAT re-solve)", "pass": True,
                     "how": "SKIPPED: ortools not installed (pip install '.[solver]')", "skipped": True})
        mixed_input = frozen_pairs
    else:
        run("build_rbl370_dual185.py", "--candidates-dir", str(DATA / "rarebench_lirical_dual100"),
            "--out", str(work / "rbl370_dual185"))
        rows += compare_dir(work / "rbl370_dual185", frozen_pairs, "rbl370_dual185",
                            ["source_cases.csv", "matched_pairs.csv", "frozen_singles.jsonl",
                             "frozen_pairs.jsonl", "quality_control.json"], manifest=True)
        mixed_input = work / "rbl370_dual185"
    run("build_rbl370_dual185_mixed.py", "--data-dir", str(mixed_input), "--out", str(work / "mixed_cardinality"))
    rows += compare_dir(work / "mixed_cardinality", frozen_pairs / "mixed_cardinality",
                        "rbl370_dual185/mixed_cardinality", ["cases_public.jsonl", "truth_private.jsonl"],
                        manifest=False)

    failures = [row for row in rows if not row["pass"]]
    if args.json:
        print(json.dumps({"files": rows}, indent=2))
    else:
        width = max(len(row["file"]) for row in rows)
        print()
        for row in rows:
            status = "SKIP" if row.get("skipped") else "PASS" if row["pass"] else "FAIL"
            print(f"{row['file']:<{width}}  {status}  ({row['how']})")
    print("\nSYNTHETIC_REGENERATION_" + ("FAIL" if failures else "PASS"))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
