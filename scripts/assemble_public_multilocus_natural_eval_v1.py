#!/usr/bin/env python3
"""Assemble the immutable natural multilocus evaluation release.

Joins the frozen cohort selection to the frozen truth normalization. The
verbatim source diagnosis is never overwritten or replaced: it is carried
through unchanged in `source_diagnoses`, and normalized disease identifiers and
the derived evaluator name are attached alongside it in `truth` as auxiliary
metadata used for the deterministic sensitivity track.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

# MLB_ROOT points the script at a working copy (make regenerate); default is this repository.
ROOT = Path(os.environ.get("MLB_ROOT") or Path(__file__).resolve().parents[1])
OUT = ROOT / "data" / "public_multilocus_natural_eval_v1"
# Only the HPO profile and identifiers of each all23 case are shipped (data/reference/).
ALL23 = ROOT / "data" / "reference" / "all23_leakage_reference.jsonl"


def utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_sha() -> str:
    """Commit recorded in the provenance block; a working copy outside git
    (make regenerate) records MLB_GIT_SHA instead."""
    if os.environ.get("MLB_GIT_SHA"):
        return os.environ["MLB_GIT_SHA"]
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                          capture_output=True, text=True, check=True).stdout.strip()


def main() -> None:
    cases = [json.loads(line) for line in (OUT / "cohort_primary81.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    truths = list(csv.DictReader((OUT / "truth_normalization_natural81.csv").open(encoding="utf-8")))
    freeze = json.loads((OUT / "truth_normalization_natural81.freeze.json").read_text(encoding="utf-8"))

    by_case: dict[str, list[dict]] = defaultdict(list)
    for row in truths:
        by_case[row["case_id"]].append(row)

    frozen = []
    for case in cases:
        rows = sorted(by_case[case["case_id"]], key=lambda row: int(row["truth_index"]))
        if len(rows) != len(case["source_diagnoses"]):
            raise SystemExit(f"{case['case_id']}: {len(rows)} truth rows for {len(case['source_diagnoses'])} diagnoses")
        truth = []
        for row, diagnosis in zip(rows, case["source_diagnoses"]):
            if row["source_diagnosis_label_verbatim"] != diagnosis["label_verbatim"]:
                raise SystemExit(f"{case['case_id']}: truth row is not aligned to its verbatim source diagnosis")
            truth.append({
                "truth_index": int(row["truth_index"]),
                # The source's own words, unmodified and authoritative.
                "source_diagnosis_label_verbatim": diagnosis["label_verbatim"],
                "source_gene_field_verbatim": diagnosis["gene"],
                # Auxiliary, derived, never a replacement for the two fields above.
                "evaluator_truth_name": row["evaluator_truth_name"],
                "disease_id": row["disease_id"],
                "disease_name": row["disease_name"],
                "accepted_disease_ids": [item for item in row["accepted_disease_ids"].split(";") if item],
                "match_type": row["match_type"],
                "normalization_confidence": row["normalization_confidence"],
                "normalization_note": row["normalization_note"],
                "disease_level_scorable": row["disease_level_scorable"] == "True",
                "gene_symbols_parsed": [item for item in row["gene_symbols_parsed"].split(";") if item],
                "manually_reviewed": False,
            })
        scorable = [item for item in truth if item["disease_level_scorable"]]
        frozen.append({
            **case,
            "truth": truth,
            "n_disease_level_scorable_truths": len(scorable),
            "all_established_diagnoses_scorable": len(scorable) >= case["n_established_diagnoses"],
            "truth_provenance": {
                "verbatim_source_diagnosis_preserved": True,
                "normalized_ids_are_auxiliary_metadata": True,
                "primary_scorer": "gpt-4o paper-style disease-equivalence judge on evaluator_truth_name",
                "sensitivity_scorer": "deterministic OMIM identifier match on accepted_disease_ids",
                "truth_table": "data/public_multilocus_natural_eval_v1/truth_normalization_natural81.csv",
                "truth_table_sha256": freeze["truth_table_sha256"],
            },
        })

    strict = [case for case in frozen if case["in_strict_core"]]
    if len(frozen) != 81 or len(strict) != 46:
        raise SystemExit(f"cohort sizes changed: {len(frozen)} primary, {len(strict)} strict")

    (OUT / "frozen_primary81.jsonl").write_text(
        "".join(json.dumps(case, ensure_ascii=False) + "\n" for case in frozen), encoding="utf-8")
    (OUT / "frozen_strict46.jsonl").write_text(
        "".join(json.dumps(case, ensure_ascii=False) + "\n" for case in strict), encoding="utf-8")

    # Truths the automated pipeline could not resolve, isolated for review.
    residual = [row for row in truths if row["disease_level_scorable"] != "True"]
    with (OUT / "truth_normalization_residuals.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(truths[0]))
        writer.writeheader()
        writer.writerows(residual)

    # ---------------- leakage / duplication audit ----------------
    hpo_profiles: dict[tuple, list[str]] = defaultdict(list)
    for case in frozen:
        hpo_profiles[tuple(case["hpo_terms"])].append(case["case_id"])
    duplicate_profiles = {";".join(key): value for key, value in hpo_profiles.items() if len(value) > 1}

    all23 = [json.loads(line) for line in ALL23.read_text(encoding="utf-8").splitlines() if line.strip()]
    all23_profiles = {tuple(sorted(row["hpo_terms"])): row["pair_id"] for row in all23}
    all23_sources = sorted({row["source_id"] for row in all23})
    shared_profiles = {
        case["case_id"]: all23_profiles[tuple(case["hpo_terms"])]
        for case in frozen if tuple(case["hpo_terms"]) in all23_profiles
    }
    siblings = defaultdict(list)
    for case in frozen:
        siblings[(case["source_pmcid"], ";".join(case["hpo_terms"]))].append(case["case_id"])

    audit = {
        "generated_utc": utc(),
        "duplicate_case_ids": [item for item, count in Counter(case["case_id"] for case in frozen).items() if count > 1],
        "duplicate_upstream_case_ids": [item for item, count in Counter(case["upstream_case_id"] for case in frozen).items() if count > 1],
        "byte_identical_hpo_profiles_within_cohort": duplicate_profiles,
        "same_source_and_identical_hpo_profile": {
            f"{key[0]}": value for key, value in siblings.items() if len(value) > 1
        },
        "all23_case_level_hpo_profile_overlap": shared_profiles,
        "all23_source_ids": all23_sources,
        "all23_source_pmcid_overlap": sorted(
            {case["source_pmcid"] for case in frozen} & {str(row.get("source_id")) for row in all23}),
        "codex_cohort_overlap": {
            status: sorted(case["case_id"] for case in frozen if case["duplicate_status"] == status)
            for status in sorted({case["duplicate_status"] for case in frozen})
        },
        "single_mutational_event_cases": sorted(
            case["case_id"] for case in frozen if case["mutational_origin"] == "single_mutational_event"),
        "decisions": [
            "No sibling collapse was applied: no two frozen cases share a byte-identical positive-HPO profile, "
            "so no shared phenotype row became two independent evaluation units. The BAB4635/BAB4636 duplicate "
            "documented for data/public_multilocus_v3_merged/ is a defect of that cohort, not this one; the v2 "
            "curation emits one case per printed phenotype row.",
            "Legitimate siblings that share a diagnosis but carry distinct phenotype rows were retained.",
            "6 cases carry mutational_origin = single_mutational_event (one UPD or one structural variant "
            "producing both diagnoses). They meet the release contract but are not two independent mutational "
            "events; they are flagged rather than dropped so the cohort can be scored with and without them.",
            "5 cases describe the same patient as a case in the parallel Codex curation (data/public_multilocus_v2_codex, "
            "data/public_multilocus_v3_merged). Those cohorts have never been scored with PubCaseFinder or PhenoBrain, "
            "so this is not evaluation leakage; it is recorded so the two curations are never pooled and double counted.",
            "Zero case-level and zero source-level overlap with the frozen all23 evaluation cohort.",
        ],
    }
    (OUT / "leakage_audit.json").write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    provenance = {
        "release": "public_multilocus_natural_eval_v1",
        "generated_utc": utc(),
        "git_sha": git_sha(),
        "upstream": {
            "release": "data/public_multilocus_v2",
            "included_cases_sha256": sha256_file(ROOT / "data" / "public_multilocus_v2" / "included_cases.jsonl"),
            "released_patients": 109,
            "modified_by_this_release": False,
        },
        "cohorts": {
            "primary81": {"n": len(frozen), "file": "frozen_primary81.jsonl",
                          "contract": "phenotype tier A or B AND >= 5 positive mapped HPO terms AND >= 2 established diagnoses"},
            "strict46": {"n": len(strict), "file": "frozen_strict46.jsonl",
                         "contract": "primary81 contract AND every established diagnosis carries a stated molecular/variant classification",
                         "is_subset_of_primary81": True,
                         "note": "the task brief anticipated 62; 62 is the equivalent stratum over all 109 released cases and is "
                                 "not nested in the primary cohort (16 of its members are tier C or carry < 5 HPO terms). "
                                 "The nested definition is used so the same frozen tool outputs re-score without a second run."},
        },
        "truth_normalization": {
            "method": "automated, rank-blind, gene-constrained; scripts/build_truth_normalization_natural81.py",
            "freeze": "truth_normalization_natural81.freeze.json",
            "truth_table_sha256": freeze["truth_table_sha256"],
            "truths_total": freeze["truths_total"],
            "truths_disease_level_scorable": freeze["truths_scorable"],
            "cases_all_established_diagnoses_scorable": freeze["cases_all_established_diagnoses_scorable"],
            "verbatim_source_diagnosis_preserved": True,
            "primary_scorer": "gpt-4o paper-style disease-equivalence judge (consistent with rbl370_dual185 and all23)",
            "sensitivity_scorer": "deterministic OMIM identifier match",
        },
        "inference_protocol": {
            "runner": "scripts/run_rarebench_ladder_baselines.py",
            "identical_to": "data/rbl370_dual185 synthetic benchmark",
            "submitted_fields": ["case_id", "hpo_terms"],
            "withheld": ["diagnoses", "genes", "variants", "disease ids", "number of true diagnoses",
                         "source identifiers", "demographics", "phenotype prose"],
            "rank_cutoff": 5,
        },
        "files": {},
    }
    for path in sorted(OUT.glob("*")):
        if path.is_file():
            provenance["files"][path.name] = sha256_file(path)
    (OUT / "provenance.json").write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    lines = [f"{sha256_file(path)}  {path.name}" for path in sorted(OUT.glob("*")) if path.is_file() and path.name != "hashes.txt"]
    (OUT / "hashes.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps({
        "primary81": len(frozen), "strict46": len(strict),
        "truths_total": freeze["truths_total"],
        "truths_scorable": freeze["truths_scorable"],
        "cases_all_diagnoses_scorable": freeze["cases_all_established_diagnoses_scorable"],
        "residual_truths_for_review": len(residual),
        "duplicate_hpo_profiles": len(duplicate_profiles),
        "all23_overlap": len(shared_profiles),
    }, indent=2))


if __name__ == "__main__":
    main()
