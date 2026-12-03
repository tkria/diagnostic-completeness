#!/usr/bin/env python3
"""Freeze the natural multilocus evaluation cohorts (primary 81, strict core 46).

Selection only: this writes the immutable case list, its HPO profiles and the
inclusion audit. Disease truths are normalized separately by
build_truth_normalization_natural81.py and merged by
assemble_public_multilocus_natural_eval_v1.py, so that the truth table can be
frozen by hash before any tool rank file is read.

The upstream release data/public_multilocus_v2/ is read-only here.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

# MLB_ROOT points the script at a working copy (make regenerate); default is this repository.
ROOT = Path(os.environ.get("MLB_ROOT") or Path(__file__).resolve().parents[1])
UPSTREAM = ROOT / "data" / "public_multilocus_v2" / "included_cases.jsonl"
OUT = ROOT / "data" / "public_multilocus_natural_eval_v1"

MIN_POSITIVE_HPO = 5
PRIMARY_TIERS = ("A", "B")


def utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_sha() -> str:
    """Commit recorded in the provenance block; a working copy outside git
    (make regenerate) records MLB_GIT_SHA instead."""
    if os.environ.get("MLB_GIT_SHA"):
        return os.environ["MLB_GIT_SHA"]
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                          capture_output=True, text=True, check=True).stdout.strip()


def is_primary(row: dict) -> bool:
    """Primary natural cohort contract (all three conditions required)."""
    return (
        row["phenotype_quality_tier"] in PRIMARY_TIERS
        and row["n_positive_hpo"] >= MIN_POSITIVE_HPO
        and row["n_established_diagnoses"] >= 2
    )


def is_strict_core(row: dict) -> bool:
    """Strict core = primary contract AND every established diagnosis carries a
    stated molecular/variant classification. Nested inside the primary cohort by
    construction, so the same frozen tool outputs re-score without a second run."""
    return is_primary(row) and (
        row["n_diagnoses_with_stated_variant_class"] >= row["n_established_diagnoses"]
    )


def sort_key(row: dict) -> tuple:
    return (row["source_pmcid"], row["source_patient_id_exactly_as_published"], row["case_id"])


def build_case(index: int, row: dict) -> dict:
    """One frozen evaluation unit. HPO terms are the positive mapped terms only."""
    hpo = sorted({term["id"] for term in row["positive_hpo_terms"]})
    return {
        "case_id": f"NAT81_{index:03d}",
        "upstream_case_id": row["case_id"],
        "cohort": "public_multilocus_natural_eval_v1",
        "source_pmcid": row["source_pmcid"],
        "source_doi": row["source_doi"],
        "source_title": row["source_title"],
        "source_patient_id": row["source_patient_id_exactly_as_published"],
        "source_location": row["source_location"],
        "source_reuse_class": row["source_reuse_class"],
        "n_diagnoses": row["n_diagnoses"],
        "n_established_diagnoses": row["n_established_diagnoses"],
        "n_diagnoses_with_stated_variant_class": row["n_diagnoses_with_stated_variant_class"],
        "diagnosis_assertion_grades": row["diagnosis_assertion_grades"],
        "source_diagnoses": [
            {
                "diagnosis_index": position,
                "label_verbatim": diagnosis["label_verbatim"],
                "gene": diagnosis["gene"],
                "variant": diagnosis["variant"],
                "zygosity_inheritance": diagnosis["zygosity_inheritance"],
                "pathogenicity_as_stated": diagnosis["pathogenicity_as_stated"],
                "phenotype_relevant": diagnosis["phenotype_relevant"],
            }
            for position, diagnosis in enumerate(row["diagnoses"], start=1)
        ],
        "hpo_terms": hpo,
        "n_positive_hpo": len(hpo),
        "negated_hpo_terms": sorted({term["id"] for term in row["negated_hpo_terms"]}),
        "phenotype_quality_tier": row["phenotype_quality_tier"],
        "phenotype_source_type": row["phenotype_source_type"],
        "hpo_source_group": "explicit_hpo" if row["phenotype_source_type"] == "SOURCE_HPO" else "mapped_patient_text",
        "mutational_origin": row["mutational_origin"],
        "molecular_confidence_status": (
            "all_diagnoses_stated_variant_class"
            if row["n_diagnoses_with_stated_variant_class"] >= row["n_established_diagnoses"]
            else "diagnosis_level_causal_assertion_only"
        ),
        "in_strict_core": is_strict_core(row),
        "duplicate_status": row["duplicate_status"],
        "eligibility_caveats": row["eligibility_caveats"],
        "upstream_curation_timestamp_utc": row["curation_timestamp_utc"],
        "source_lineage": "data/public_multilocus_v2/included_cases.jsonl",
    }


def main() -> None:
    upstream = [json.loads(line) for line in UPSTREAM.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(upstream) != 109:
        raise SystemExit(f"expected 109 released upstream cases, found {len(upstream)}")

    primary_rows = sorted((row for row in upstream if is_primary(row)), key=sort_key)
    cases = [build_case(index, row) for index, row in enumerate(primary_rows, start=1)]
    strict = [case for case in cases if case["in_strict_core"]]

    if len(cases) != 81:
        raise SystemExit(f"primary cohort must be 81 cases, computed {len(cases)}")
    if len(strict) != 46:
        raise SystemExit(f"strict core must be 46 cases, computed {len(strict)}")
    if len({case["case_id"] for case in cases}) != len(cases):
        raise SystemExit("duplicate frozen case_id")
    if not {case["case_id"] for case in strict} <= {case["case_id"] for case in cases}:
        raise SystemExit("strict core is not a subset of the primary cohort")

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "cohort_primary81.jsonl").write_text(
        "".join(json.dumps(case, ensure_ascii=False) + "\n" for case in cases), encoding="utf-8")
    (OUT / "cohort_strict46.jsonl").write_text(
        "".join(json.dumps(case, ensure_ascii=False) + "\n" for case in strict), encoding="utf-8")

    manifest_fields = [
        "case_id", "upstream_case_id", "source_pmcid", "source_doi", "source_patient_id",
        "n_diagnoses", "n_established_diagnoses", "n_diagnoses_with_stated_variant_class",
        "diagnosis_labels", "diagnosis_genes", "n_positive_hpo", "hpo_terms",
        "phenotype_quality_tier", "phenotype_source_type", "hpo_source_group",
        "molecular_confidence_status", "mutational_origin", "duplicate_status",
        "in_strict_core", "source_reuse_class", "source_lineage",
    ]

    def manifest_row(case: dict) -> dict:
        return {
            **{key: case[key] for key in manifest_fields if key in case},
            "diagnosis_labels": " | ".join(d["label_verbatim"] for d in case["source_diagnoses"]),
            "diagnosis_genes": " | ".join(d["gene"] for d in case["source_diagnoses"]),
            "hpo_terms": ";".join(case["hpo_terms"]),
        }

    for name, subset in (("primary81_manifest.csv", cases), ("strict46_manifest.csv", strict)):
        with (OUT / name).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=manifest_fields)
            writer.writeheader()
            writer.writerows(manifest_row(case) for case in subset)

    # Inclusion audit over all 109 released upstream cases, including the two
    # rejected strict-core definitions so the discrepancy stays inspectable.
    primary_ids = {row["case_id"] for row in primary_rows}
    frozen_by_upstream = {case["upstream_case_id"]: case["case_id"] for case in cases}
    audit = []
    for row in sorted(upstream, key=sort_key):
        primary = is_primary(row)
        classified = row["n_diagnoses_with_stated_variant_class"] >= row["n_established_diagnoses"]
        audit.append({
            "upstream_case_id": row["case_id"],
            "frozen_case_id": frozen_by_upstream.get(row["case_id"], ""),
            "source_pmcid": row["source_pmcid"],
            "source_patient_id": row["source_patient_id_exactly_as_published"],
            "phenotype_quality_tier": row["phenotype_quality_tier"],
            "n_positive_hpo": row["n_positive_hpo"],
            "n_established_diagnoses": row["n_established_diagnoses"],
            "n_diagnoses_with_stated_variant_class": row["n_diagnoses_with_stated_variant_class"],
            "meets_tier_A_or_B": row["phenotype_quality_tier"] in PRIMARY_TIERS,
            "meets_min_5_positive_hpo": row["n_positive_hpo"] >= MIN_POSITIVE_HPO,
            "meets_two_established_diagnoses": row["n_established_diagnoses"] >= 2,
            "all_diagnoses_stated_variant_class": classified,
            "in_primary81": primary,
            "in_strict_core46": primary and classified,
            "in_report_molecular_stratum62": classified,
            "exclusion_reason": "" if primary else "; ".join(filter(None, [
                "" if row["phenotype_quality_tier"] in PRIMARY_TIERS else f"phenotype tier {row['phenotype_quality_tier']}",
                "" if row["n_positive_hpo"] >= MIN_POSITIVE_HPO else f"{row['n_positive_hpo']} positive HPO terms (< {MIN_POSITIVE_HPO})",
                "" if row["n_established_diagnoses"] >= 2 else f"{row['n_established_diagnoses']} established diagnoses",
            ])),
        })
    with (OUT / "inclusion_audit.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(audit[0]))
        writer.writeheader()
        writer.writerows(audit)

    summary = {
        "generated_utc": utc(),
        "git_sha": git_sha(),
        "upstream_release": "data/public_multilocus_v2",
        "upstream_included_cases_sha256": sha256_file(UPSTREAM),
        "upstream_released_patients": len(upstream),
        "primary_cohort_n": len(cases),
        "strict_core_n": len(strict),
        "strict_core_is_subset_of_primary": True,
        "primary_contract": {
            "phenotype_quality_tier_in": list(PRIMARY_TIERS),
            "min_positive_hpo_terms": MIN_POSITIVE_HPO,
            "min_established_diagnoses": 2,
        },
        "strict_core_contract": "primary contract AND n_diagnoses_with_stated_variant_class >= n_established_diagnoses",
        "rejected_strict_core_definition": {
            "report_molecular_stratum_n": sum(row["in_report_molecular_stratum62"] for row in audit),
            "reason_rejected": "not nested in the primary cohort: 16 of its members are Tier C or carry fewer than 5 positive HPO terms",
            "intersection_with_primary": len(strict),
        },
        "composition": {
            "phenotype_quality_tier": {tier: sum(1 for c in cases if c["phenotype_quality_tier"] == tier) for tier in PRIMARY_TIERS},
            "hpo_source_group": {group: sum(1 for c in cases if c["hpo_source_group"] == group) for group in ("explicit_hpo", "mapped_patient_text")},
            "n_established_diagnoses": {str(n): sum(1 for c in cases if c["n_established_diagnoses"] == n) for n in sorted({c["n_established_diagnoses"] for c in cases})},
            "mutational_origin": {origin: sum(1 for c in cases if c["mutational_origin"] == origin) for origin in sorted({c["mutational_origin"] for c in cases})},
            "duplicate_status": {status: sum(1 for c in cases if c["duplicate_status"] == status) for status in sorted({c["duplicate_status"] for c in cases})},
            "distinct_sources": len({c["source_pmcid"] for c in cases}),
            "positive_hpo_min": min(c["n_positive_hpo"] for c in cases),
            "positive_hpo_max": max(c["n_positive_hpo"] for c in cases),
        },
    }
    (OUT / "cohort_selection.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
