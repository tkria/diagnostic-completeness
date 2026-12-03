#!/usr/bin/env python3
"""One-command dataset validation: rebuild both cohorts, compare, summarise.

Runs ``rebuild_synthetic_dataset.py`` and ``rebuild_natural_dataset.py``, folds
their per-field checks into the headline groups a reader cares about, and
prints a PASS/FAIL line per group.

Every number printed here is recomputed from the frozen artifacts by the
rebuild scripts.  Nothing is hard-coded as an analysis source.

Standard library only.  No network, no API key, no model inference.  Each
rebuild runs in a child interpreter under an audit hook that raises on any
outbound socket connection or subprocess launch, so "offline" is enforced
rather than asserted.

Usage::

    python3 scripts/validate_dataset_reproduction.py
    python3 scripts/validate_dataset_reproduction.py --json
    make reproduce-datasets
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# Reporting groups: (printed label, dataset, substrings any of which selects a
# check).  A group with no matching check is itself a failure -- that is how a
# silently dropped check surfaces.
GROUPS: list[tuple[str, str, tuple[str, ...]]] = [
    ("Synthetic source cases", "rbl370_dual185",
     ("source cases:", "singles: canonical ID set", "singles: field case_id",
      "singles: field source_case_id")),
    ("Synthetic pairs", "rbl370_dual185",
     ("pairs: count", "pairs: canonical ID set", "pairs: field pair_id",
      "tier quotas", "candidate-pool tier sizes", "matched_pairs.csv:")),
    ("Synthetic pair disjointness", "rbl370_dual185",
     ("pair disjointness", "no same-disease pair", "pairs: field source_case_a",
      "pairs: field source_case_b")),
    ("Synthetic strata", "rbl370_dual185",
     ("pairs: field tier", "quality control block")),
    ("Synthetic HPO unions", "rbl370_dual185",
     ("singles: field hpo_terms", "pairs: field hpo_terms", "pairs: field n_union_hpo")),
    ("Synthetic diagnoses", "rbl370_dual185",
     ("singles: field truth", "pairs: field truth", "singles: field rarebench_truth_ids")),
    ("Synthetic content hashes", "rbl370_dual185", ("sha256 of the rebuilt bytes",)),

    ("Natural released cohort", "public_multilocus_natural_eval_v1",
     ("parent released cohort",)),
    ("Natural primary cohort", "public_multilocus_natural_eval_v1",
     ("primary cohort: canonical ID set", "primary cohort: field case_id",
      "frozen primary (with truths): canonical ID set")),
    ("Natural exact-dual subset", "public_multilocus_natural_eval_v1",
     ("exact-dual stratum", "exact-dual and triple strata partition")),
    ("Natural triple subset", "public_multilocus_natural_eval_v1", ("triple stratum",)),
    ("Natural strict subset", "public_multilocus_natural_eval_v1",
     ("strict subset:", "frozen strict (with truths): canonical ID set")),
    ("Natural HPO profiles", "public_multilocus_natural_eval_v1",
     ("primary cohort: field hpo_terms", "primary cohort: field negated_hpo_terms",
      "frozen primary (with truths): field hpo_terms")),
    ("Natural diagnoses", "public_multilocus_natural_eval_v1",
     ("field source_diagnoses", "frozen primary (with truths): field truth",
      "field n_established_diagnoses")),
    ("Natural provenance tiers", "public_multilocus_natural_eval_v1",
     ("provenance tier", "source citation IDs", "reuse class",
      "field phenotype_quality_tier")),
    ("Natural source-fidelity subsets", "public_multilocus_natural_eval_v1", ("source-fidelity subsets",)),
    ("Natural prose-strip link", "public_multilocus_natural_eval_v1", ("parent released cohort: pre-strip",)),
    ("Natural content hashes", "public_multilocus_natural_eval_v1",
     ("sha256 of the rebuilt bytes",)),
]


# Executed by the child interpreter before the rebuild script.  Any attempt to
# open a network connection or spawn a process aborts the run, so a rebuild
# that quietly reached for a model API could not report PASS.
OFFLINE_GUARD = """
import sys

_BLOCKED = ("socket.connect", "socket.getaddrinfo", "urllib.Request",
            "subprocess.Popen", "os.exec", "os.system")


def _guard(event, args):
    if event in _BLOCKED:
        raise RuntimeError("offline violation: dataset reconstruction attempted " + event)


sys.addaudithook(_guard)
"""


def run(script: str) -> dict:
    """Run one rebuild script in a child interpreter, offline-guarded, and parse
    its JSON report."""
    completed = subprocess.run(
        [sys.executable, "-c",
         OFFLINE_GUARD + "\nimport runpy, sys\n"
         "sys.argv = [%r, '--json']\n"
         "runpy.run_path(%r, run_name='__main__')\n"
         % (str(REPO / "scripts" / script), str(REPO / "scripts" / script))],
        cwd=REPO, capture_output=True, text=True)
    if not completed.stdout.strip():
        raise SystemExit(f"{script} produced no report\n{completed.stderr}")
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise SystemExit(f"{script} report is not JSON: {error}\n{completed.stdout[:400]}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    reports = {report["dataset"]: report for report in
               (run("rebuild_synthetic_dataset.py"), run("rebuild_natural_dataset.py"))}

    rows = []
    for label, dataset, needles in GROUPS:
        checks = [check for check in reports[dataset]["checks"]
                  if any(needle in check["check"] for needle in needles)]
        failures = [check for check in checks if not check["pass"]]
        rows.append({
            "group": label,
            "dataset": dataset,
            "n_checks": len(checks),
            "pass": bool(checks) and not failures,
            "failures": [check["check"] for check in failures],
            "empty": not checks,
        })

    # Every individual check must land in at least one group, or the summary is
    # hiding something.
    covered = set()
    for label, dataset, needles in GROUPS:
        for check in reports[dataset]["checks"]:
            if any(needle in check["check"] for needle in needles):
                covered.add((dataset, check["check"]))
    uncovered = [(dataset, check["check"])
                 for dataset, report in reports.items()
                 for check in report["checks"]
                 if (dataset, check["check"]) not in covered]
    uncovered_failures = [item for item in uncovered
                          if not next(check for check in reports[item[0]]["checks"]
                                      if check["check"] == item[1])["pass"]]

    if args.json:
        print(json.dumps({"groups": rows, "uncovered_checks": len(uncovered),
                          "uncovered_failures": uncovered_failures,
                          "total_checks": sum(len(r["checks"]) for r in reports.values()),
                          "total_failures": sum(r["failures"] for r in reports.values())}, indent=2))
    else:
        width = max(len(row["group"]) for row in rows)
        print()
        for row in rows:
            dots = "." * (width + 6 - len(row["group"]))
            status = "PASS" if row["pass"] else ("NO CHECKS" if row["empty"] else "FAIL")
            print(f"{row['group']} {dots} {status}  ({row['n_checks']} checks)")
            for failure in row["failures"]:
                print(f"    - {failure}")
        print()
        print(f"{sum(len(r['checks']) for r in reports.values())} field-level checks, "
              f"{sum(r['failures'] for r in reports.values())} failures, "
              f"{len(uncovered)} not folded into a headline group")

    total_failures = sum(report["failures"] for report in reports.values())
    grouped_failures = [row for row in rows if not row["pass"]]
    if total_failures or grouped_failures or uncovered_failures:
        print("\nDATASET_REPRODUCTION_FAIL", file=sys.stderr)
        return 1
    print("\nDATASET_REPRODUCTION_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
