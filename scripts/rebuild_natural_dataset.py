#!/usr/bin/env python3
"""Deterministically reconstruct the released natural (literature) cohort.

SCOPE
-----
This script does NOT re-run the literature search.  Live database retrieval is
not deterministic and is not claimed to be reproducible byte-for-byte; the
search protocol is documented separately in
``docs/LITERATURE_COHORT_CONSTRUCTION.md``.

What this script *does* prove is DATASET RECONSTRUCTION: starting only from the
frozen curated source manifest, every released cohort and subset rebuilds
exactly, by canonical identifier.

FROZEN INPUT (treated as read-only)
-----------------------------------
    data/public_multilocus_v2/included_cases.jsonl
        the curated parent cohort -- one record per released patient, carrying
        the source citation, the verbatim published diagnoses, the mapped HPO
        profile, and the curation grades.

    data/public_multilocus_natural_eval_v1/truth_normalization_natural81.csv
        the frozen, rank-blind disease normalization table (hash-pinned in
        truth_normalization_natural81.freeze.json before any tool output was
        read).

    data/natural_source_validation/case_validation.tsv
        the case-level source-fidelity review (62 CONFIRMED / 11 AMBIGUOUS /
        8 UNSUPPORTED), from which the sensitivity subsets are derived.

The released ``included_cases.jsonl`` has its publisher prose withheld
(scripts/rehydrate_prose.py restores it).  Its sha256 therefore differs from
the one the selection record pins; the link is checked through
``prose_strip_manifest.json``, which records the sha256 before and after.

RECONSTRUCTED (recomputed, never copied)
----------------------------------------
    * the parent released natural cohort
    * the primary evaluation cohort, including canonical NAT81_* identifiers
    * the exact-dual analysis stratum   (exactly 2 established diagnoses)
    * the triple/multi analysis stratum (3 or more established diagnoses)
    * the strict molecular-confidence subset
    * the frozen truth join (verbatim diagnosis + normalized identifiers)
    * the source-fidelity sensitivity subsets (73 non-UNSUPPORTED, 62 CONFIRMED)

Each is then compared field-by-field against the frozen authoritative release.
Counts are read back from the frozen artifacts, never hard-coded as an
analysis source.

Standard library only.  No network, no API key, no model inference.

Usage::

    python3 scripts/rebuild_natural_dataset.py
    python3 scripts/rebuild_natural_dataset.py --out DIR
    python3 scripts/rebuild_natural_dataset.py --json
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UPSTREAM = REPO / "data" / "public_multilocus_v2" / "included_cases.jsonl"
NATURAL = REPO / "data" / "public_multilocus_natural_eval_v1"
VALIDATION = REPO / "data" / "natural_source_validation"
STRIP_MANIFEST = REPO / "data" / "public_multilocus_v2" / "prose_strip_manifest.json"

# --- Frozen selection contract, re-declared from the specification ----------
MIN_POSITIVE_HPO = 5
PRIMARY_TIERS = ("A", "B")


class RebuildError(Exception):
    """Any deviation from the frozen authority. Always fatal."""


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# Selection contract
# ---------------------------------------------------------------------------

def is_primary(row: dict) -> bool:
    return (row["phenotype_quality_tier"] in PRIMARY_TIERS
            and row["n_positive_hpo"] >= MIN_POSITIVE_HPO
            and row["n_established_diagnoses"] >= 2)


def is_strict_core(row: dict) -> bool:
    return is_primary(row) and row["n_diagnoses_with_stated_variant_class"] >= row["n_established_diagnoses"]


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


def join_truths(cases: list[dict]) -> list[dict]:
    """Attach the frozen normalized truths to each case.

    The verbatim published diagnosis is authoritative and is never overwritten:
    normalized identifiers are attached alongside it as auxiliary metadata.
    """
    truths = read_csv(NATURAL / "truth_normalization_natural81.csv")
    freeze = json.loads((NATURAL / "truth_normalization_natural81.freeze.json").read_text(encoding="utf-8"))

    on_disk = sha256_file(NATURAL / "truth_normalization_natural81.csv")
    if on_disk != freeze["truth_table_sha256"]:
        raise RebuildError(
            f"truth table hash drift: freeze pins {freeze['truth_table_sha256']}, disk has {on_disk}")

    by_case: dict[str, list[dict]] = defaultdict(list)
    for row in truths:
        by_case[row["case_id"]].append(row)

    frozen = []
    for case in cases:
        rows = sorted(by_case[case["case_id"]], key=lambda row: int(row["truth_index"]))
        if len(rows) != len(case["source_diagnoses"]):
            raise RebuildError(
                f"{case['case_id']}: {len(rows)} truth rows for {len(case['source_diagnoses'])} diagnoses")
        truth = []
        for row, diagnosis in zip(rows, case["source_diagnoses"]):
            if row["source_diagnosis_label_verbatim"] != diagnosis["label_verbatim"]:
                raise RebuildError(f"{case['case_id']}: truth row is not aligned to its verbatim diagnosis")
            truth.append({
                "truth_index": int(row["truth_index"]),
                "source_diagnosis_label_verbatim": diagnosis["label_verbatim"],
                "source_gene_field_verbatim": diagnosis["gene"],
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
    return frozen


# ---------------------------------------------------------------------------
# Source-fidelity sensitivity subsets
# ---------------------------------------------------------------------------

def rebuild_subsets(cases: list[dict]) -> list[dict]:
    """The post-hoc sensitivity subsets, from the per-case validation status.

    B_EXCLUDE_UNSUPPORTED drops the UNSUPPORTED records; C_CONFIRMED_ONLY keeps
    only CONFIRMED.  The statuses come from the case-level source review
    (scripts/build_natural_source_validation.py); neither subset replaces
    the 81-case primary cohort.
    """
    status = {row["canonical_case_id"]: row for row in
              csv.DictReader((VALIDATION / "case_validation.tsv").open(encoding="utf-8", newline=""), delimiter="\t")}
    rows = []
    for case in sorted(cases, key=lambda c: c["case_id"]):
        overall = status[case["case_id"]]["overall_status"]
        rows.append({
            "canonical_case_id": case["case_id"],
            "n_established_diagnoses": str(case["n_established_diagnoses"]),
            "overall_source_validation_status": overall,
            "in_strict_core": str(case["in_strict_core"]),
            "in_A_ORIGINAL_PRIMARY": "True",
            "in_B_EXCLUDE_UNSUPPORTED": str(overall != "UNSUPPORTED"),
            "in_C_CONFIRMED_ONLY": str(overall == "CONFIRMED"),
        })
    return rows


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------

def compare_by_id(rebuilt: list[dict], frozen: list[dict], key: str, label: str,
                  checks: list[dict], fields: list[str] | None = None) -> None:
    rebuilt_by_id = {row[key]: row for row in rebuilt}
    frozen_by_id = {row[key]: row for row in frozen}
    missing = sorted(set(frozen_by_id) - set(rebuilt_by_id))
    extra = sorted(set(rebuilt_by_id) - set(frozen_by_id))
    checks.append({
        "check": f"{label}: canonical ID set",
        "pass": not missing and not extra,
        "detail": f"{len(frozen_by_id)} frozen, {len(rebuilt_by_id)} rebuilt"
                  + (f"; missing {missing[:5]}" if missing else "")
                  + (f"; unexpected {extra[:5]}" if extra else ""),
    })
    if missing or extra:
        return
    for field in (fields if fields is not None else sorted({f for row in frozen for f in row})):
        bad = [case_id for case_id in sorted(frozen_by_id)
               if rebuilt_by_id[case_id].get(field, "<absent>") != frozen_by_id[case_id].get(field, "<absent>")]
        checks.append({
            "check": f"{label}: field {field}",
            "pass": not bad,
            "detail": f"{len(frozen_by_id) - len(bad)}/{len(frozen_by_id)} identical"
                      + (f"; first mismatch {bad[0]}" if bad else ""),
        })


def serialize(rows: list[dict]) -> str:
    """Byte-for-byte the frozen JSONL encoding."""
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, help="also write the rebuilt artifacts to this directory")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    checks: list[dict] = []

    # ---- parent released cohort -------------------------------------------
    upstream = read_jsonl(UPSTREAM)
    selection = json.loads((NATURAL / "cohort_selection.json").read_text(encoding="utf-8"))
    checks.append({
        "check": "parent released cohort: size matches the frozen selection record",
        "pass": len(upstream) == selection["upstream_released_patients"],
        "detail": f"{len(upstream)} records vs {selection['upstream_released_patients']} recorded",
    })
    strip = json.loads(STRIP_MANIFEST.read_text(encoding="utf-8"))["files"]["public_multilocus_v2/included_cases.jsonl"]
    checks.append({
        "check": "parent released cohort: sha256 matches the prose-strip record",
        "pass": sha256_file(UPSTREAM) == strip["sha256_after"],
        "detail": sha256_file(UPSTREAM)[:16],
    })
    checks.append({
        "check": "parent released cohort: pre-strip sha256 matches the frozen selection record",
        "pass": strip["sha256_before"] == selection["upstream_included_cases_sha256"],
        "detail": strip["sha256_before"][:16],
    })
    checks.append({
        "check": "parent released cohort: patient identifiers are unique",
        "pass": len({row["case_id"] for row in upstream}) == len(upstream),
        "detail": f"{len({row['case_id'] for row in upstream})} distinct",
    })

    # ---- primary evaluation cohort ----------------------------------------
    primary_rows = sorted((row for row in upstream if is_primary(row)), key=sort_key)
    cases = [build_case(index, row) for index, row in enumerate(primary_rows, start=1)]
    frozen_cohort = read_jsonl(NATURAL / "cohort_primary81.jsonl")
    compare_by_id(cases, frozen_cohort, "case_id", "primary cohort", checks)

    # ---- strict subset -----------------------------------------------------
    strict = [case for case in cases if case["in_strict_core"]]
    frozen_strict = read_jsonl(NATURAL / "cohort_strict46.jsonl")
    checks.append({
        "check": "strict subset: nested inside the primary cohort",
        "pass": {case["case_id"] for case in strict} <= {case["case_id"] for case in cases},
        "detail": f"{len(strict)} of {len(cases)}",
    })
    compare_by_id(strict, frozen_strict, "case_id", "strict subset", checks)

    # ---- truth join --------------------------------------------------------
    frozen_joined = join_truths(cases)
    frozen_primary81 = read_jsonl(NATURAL / "frozen_primary81.jsonl")
    frozen_strict46 = read_jsonl(NATURAL / "frozen_strict46.jsonl")
    compare_by_id(frozen_joined, frozen_primary81, "case_id", "frozen primary (with truths)", checks)
    compare_by_id([case for case in frozen_joined if case["in_strict_core"]], frozen_strict46,
                  "case_id", "frozen strict (with truths)", checks)

    for name, rows, path in (("frozen_primary81.jsonl", frozen_joined, NATURAL / "frozen_primary81.jsonl"),
                             ("frozen_strict46.jsonl",
                              [case for case in frozen_joined if case["in_strict_core"]],
                              NATURAL / "frozen_strict46.jsonl")):
        rebuilt_digest = hashlib.sha256(serialize(rows).encode("utf-8")).hexdigest()
        checks.append({
            "check": f"{name}: sha256 of the rebuilt bytes",
            "pass": rebuilt_digest == sha256_file(path),
            "detail": f"rebuilt {rebuilt_digest[:16]} vs frozen {sha256_file(path)[:16]}",
        })

    # ---- analysis strata: exact-dual and triple ----------------------------
    # These are derived memberships, not separate files.  Their sizes are
    # checked against the composition the frozen selection record reports.
    exact_dual = [case for case in frozen_joined if case["n_established_diagnoses"] == 2]
    triples = [case for case in frozen_joined if case["n_established_diagnoses"] >= 3]
    checks.append({
        "check": "exact-dual stratum: size matches the frozen selection composition",
        "pass": len(exact_dual) == selection["composition"]["n_established_diagnoses"].get("2"),
        "detail": f"rebuilt {len(exact_dual)}; composition {selection['composition']['n_established_diagnoses']}",
    })
    checks.append({
        "check": "triple stratum: size matches the frozen selection composition",
        "pass": len(triples) == sum(count for key, count in
                                    selection["composition"]["n_established_diagnoses"].items() if int(key) >= 3),
        "detail": f"rebuilt {len(triples)}; composition {selection['composition']['n_established_diagnoses']}",
    })
    checks.append({
        "check": "exact-dual and triple strata partition the primary cohort",
        "pass": len(exact_dual) + len(triples) == len(frozen_joined)
                and not ({c["case_id"] for c in exact_dual} & {c["case_id"] for c in triples}),
        "detail": f"{len(exact_dual)} + {len(triples)} = {len(frozen_joined)}",
    })

    # ---- provenance tiers and citations ------------------------------------
    for field, label in (("source_pmcid", "source citation IDs"),
                         ("phenotype_quality_tier", "provenance tier"),
                         ("source_reuse_class", "reuse class")):
        bad = [case["case_id"] for case, frozen in
               zip(sorted(cases, key=lambda c: c["case_id"]),
                   sorted(frozen_cohort, key=lambda c: c["case_id"]))
               if case[field] != frozen[field]]
        checks.append({"check": f"primary cohort: {label} reproduce",
                       "pass": not bad, "detail": f"{len(cases) - len(bad)}/{len(cases)} identical"})

    # ---- source-fidelity sensitivity subsets ------------------------------
    subsets = rebuild_subsets(cases)
    frozen_subsets = [{key: row[key] for key in subsets[0]} for row in
                      csv.DictReader((VALIDATION / "subset_membership.tsv").open(encoding="utf-8", newline=""),
                                     delimiter="\t")]
    compare_by_id(subsets, frozen_subsets, "canonical_case_id", "source-fidelity subsets", checks)
    counts = {status: sum(row["overall_source_validation_status"] == status for row in subsets)
              for status in ("CONFIRMED", "AMBIGUOUS", "UNSUPPORTED")}
    checks.append({
        "check": "source-fidelity subsets: 81 primary, 73 excluding UNSUPPORTED, 62 CONFIRMED_ONLY",
        "pass": (len(subsets), sum(row["in_B_EXCLUDE_UNSUPPORTED"] == "True" for row in subsets),
                 sum(row["in_C_CONFIRMED_ONLY"] == "True" for row in subsets)) == (81, 73, 62),
        "detail": f"statuses {counts}",
    })

    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "cohort_primary81.jsonl").write_text(serialize(cases), encoding="utf-8")
        (args.out / "cohort_strict46.jsonl").write_text(serialize(strict), encoding="utf-8")
        (args.out / "frozen_primary81.jsonl").write_text(serialize(frozen_joined), encoding="utf-8")
        (args.out / "frozen_strict46.jsonl").write_text(
            serialize([case for case in frozen_joined if case["in_strict_core"]]), encoding="utf-8")
        (args.out / "strata.json").write_text(json.dumps({
            "parent_released_cohort": len(upstream),
            "primary_evaluation_cohort": len(cases),
            "exact_dual_stratum": len(exact_dual),
            "triple_stratum": len(triples),
            "strict_subset": len(strict),
            "source_fidelity_non_unsupported": sum(row["in_B_EXCLUDE_UNSUPPORTED"] == "True" for row in subsets),
            "source_fidelity_confirmed_only": sum(row["in_C_CONFIRMED_ONLY"] == "True" for row in subsets),
        }, indent=2) + "\n", encoding="utf-8")

    failures = [check for check in checks if not check["pass"]]
    if args.json:
        print(json.dumps({"dataset": "public_multilocus_natural_eval_v1",
                          "checks": checks, "failures": len(failures)}, indent=2))
    else:
        width = max(len(check["check"]) for check in checks)
        for check in checks:
            print(f"  {check['check']:<{width}} .... {'PASS' if check['pass'] else 'FAIL'}")
            if not check["pass"]:
                print(f"      {check['detail']}")
        print(f"\n{len(checks)} checks, {len(failures)} failures")

    if failures:
        print("NATURAL_REBUILD_FAIL", file=sys.stderr)
        return 1
    # In --json mode the verdict goes to stderr so stdout stays parseable.
    print("NATURAL_REBUILD_PASS", file=sys.stderr if args.json else sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
