#!/usr/bin/env python3
"""Deterministically reconstruct the frozen synthetic benchmark (rbl370/dual185).

WHAT THIS REBUILDS, AND FROM WHAT
---------------------------------
The synthetic cohort is two artifacts:

    data/rbl370_dual185/frozen_singles.jsonl   370 single-diagnosis source cases
    data/rbl370_dual185/frozen_pairs.jsonl     185 disjoint synthetic duals

This script rebuilds both, plus ``quality_control.json``, from three frozen
*inputs* that it treats as read-only primitives:

    data/rarebench_lirical_dual100/source_cases.csv     370 eligible sources
                                                        (HPO profiles, truths)
    data/rarebench_lirical_dual100/candidate_pairs.csv  67,692 cross-disease
                                                        candidates with the
                                                        Resnik-SBMA similarity
                                                        and tercile tier
    data/rbl370_dual185/matched_pairs.csv               the frozen CP-SAT
                                                        perfect matching:
                                                        WHICH 185 candidates
                                                        were selected

Everything downstream of that selection is *recomputed here from first
principles*, not copied: tier quotas, the pair ordering rule, canonical pair
IDs, HPO unions, union counts, truth-diagnosis sets, the degenerate-pair
covariates, and the full QC block.  The rebuilt records are then compared,
by canonical identifier, against the frozen authoritative files.

WHAT THIS DOES **NOT** REDO
---------------------------
The selection itself.  Pair membership was produced by a deterministic
two-stage CP-SAT perfect matching (ortools 9.15.6755, seed 20260905, ~220 s of
solve time) in ``scripts/build_rbl370_dual185.py``.  Re-solving requires a
third-party solver and is therefore outside the standard-library-only offline
reproduction contract.  ``matched_pairs.csv`` — the solver's output — is
consumed here as a frozen input, and only the columns identifying the
selection (``pair_candidate_id``, ``source_case_a``, ``source_case_b``) are
read from it.  Every other column of ``matched_pairs.csv`` is recomputed and
checked against the frozen file, so a corrupted selection record cannot pass
silently.  To re-run the solver itself, see ``scripts/build_rbl370_dual185.py``
and the ``cohort`` extra in ``pyproject.toml``.

Standard library only.  No network, no API key, no model inference.

Usage::

    python3 scripts/rebuild_synthetic_dataset.py            # rebuild + compare
    python3 scripts/rebuild_synthetic_dataset.py --out DIR  # also write the
                                                            # rebuilt files
    python3 scripts/rebuild_synthetic_dataset.py --json     # machine-readable
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DUAL100 = REPO / "data" / "rarebench_lirical_dual100"
FROZEN = REPO / "data" / "rbl370_dual185"

# Frozen construction constants, re-declared from the build specification
# rather than imported, so that a change to the builder cannot silently
# validate itself.  See data/rbl370_dual185/manifest.json.
DEGENERATE_MAX_SUBSUMPTION = 0.8
DEGENERATE_MIN_MEMBER_HPO = 4
EXPECTED_CANDIDATE_PAIRS = 67692


class RebuildError(Exception):
    """Any deviation from the frozen authority. Always fatal."""


# ---------------------------------------------------------------------------
# Frozen inputs
# ---------------------------------------------------------------------------

def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_sources() -> dict[str, dict]:
    """The 370 eligible RareBench-LIRICAL source cases.

    Read from the dual100 freeze, which is the upstream authority: the dual185
    cohort performed no new similarity computation and no new eligibility call.
    """
    rows = [row for row in read_csv(DUAL100 / "source_cases.csv") if row["included"] == "true"]
    if not rows:
        raise RebuildError("no eligible sources in dual100 source_cases.csv")
    by_id = {row["source_case_id"]: row for row in rows}
    if len(by_id) != len(rows):
        raise RebuildError("duplicate source_case_id in dual100 source_cases.csv")
    return by_id


def load_candidate_pairs() -> dict[str, dict]:
    rows = read_csv(DUAL100 / "candidate_pairs.csv")
    if len(rows) != EXPECTED_CANDIDATE_PAIRS:
        raise RebuildError(
            f"expected {EXPECTED_CANDIDATE_PAIRS} candidate pairs, found {len(rows)}")
    return {row["pair_candidate_id"]: row for row in rows}


# ---------------------------------------------------------------------------
# Reconstruction
# ---------------------------------------------------------------------------

def assign_quotas(candidates: dict[str, dict]) -> tuple[dict[str, int], dict[str, int]]:
    """Recomputed, not read: the 61-quota goes to the tier with the smallest raw
    candidate pool, ties broken by ascending tier name."""
    pool_sizes = Counter(row["tier"] for row in candidates.values())
    smallest = sorted(pool_sizes.items(), key=lambda kv: (kv[1], kv[0]))[0][0]
    quotas = {"low_overlap": 62, "moderate_overlap": 62, "high_overlap": 62}
    quotas[smallest] = 61
    return quotas, dict(pool_sizes)


def selected_candidate_ids() -> list[tuple[str, str, str]]:
    """The frozen CP-SAT selection: (pair_candidate_id, source_a, source_b).

    Only these three columns are trusted from matched_pairs.csv.  Everything
    else in that file is recomputed and compared.
    """
    rows = read_csv(FROZEN / "matched_pairs.csv")
    selection = [(row["pair_candidate_id"], row["source_case_a"], row["source_case_b"]) for row in rows]
    if len({item[0] for item in selection}) != len(selection):
        raise RebuildError("matched_pairs.csv selects the same candidate pair twice")
    return selection


def rebuild_pairs(selection: list[tuple[str, str, str]],
                  candidates: dict[str, dict],
                  sources: dict[str, dict],
                  quotas: dict[str, int]) -> list[dict]:
    """Rebuild the 185 dual records, including their canonical pair IDs.

    The ordering rule and the ID format are re-derived from the frozen
    specification: sort by (tier, Resnik-SBMA similarity, candidate ID), then
    number within tier.  Nothing about the ID is read from the frozen file.
    """
    chosen = []
    for candidate_id, source_a, source_b in selection:
        row = candidates.get(candidate_id)
        if row is None:
            raise RebuildError(f"selected candidate {candidate_id} is absent from candidate_pairs.csv")
        if (row["source_case_a"], row["source_case_b"]) != (source_a, source_b):
            raise RebuildError(
                f"{candidate_id}: selection names {source_a}/{source_b} but the candidate "
                f"pool names {row['source_case_a']}/{row['source_case_b']}")
        chosen.append(row)

    width = max(2, len(str(max(quotas.values()))))
    tier_count: Counter[str] = Counter()
    pairs: list[dict] = []
    for row in sorted(chosen, key=lambda item: (item["tier"],
                                                float(item["patient_profile_similarity_resnik_sbma"]),
                                                item["pair_candidate_id"])):
        tier_count[row["tier"]] += 1
        pair_id = f"RBL185_{row['tier'].replace('_overlap', '').upper()}_{tier_count[row['tier']]:0{width}d}"
        left, right = sources[row["source_case_a"]], sources[row["source_case_b"]]
        left_terms = set(left["hpo_terms"].split(";"))
        right_terms = set(right["hpo_terms"].split(";"))
        union = sorted(left_terms | right_terms)
        shared = len(left_terms & right_terms)
        subsumption_a_in_b = shared / len(left_terms) if left_terms else 0.0
        subsumption_b_in_a = shared / len(right_terms) if right_terms else 0.0
        pairs.append({
            "pair_id": pair_id,
            "tier": row["tier"],
            "pair_candidate_id": row["pair_candidate_id"],
            "source_case_a": left["source_case_id"],
            "source_case_b": right["source_case_id"],
            "truth": [
                {"disease_id": left["ground_truth_disease_id"], "disease_name": left["ground_truth_disease_name"]},
                {"disease_id": right["ground_truth_disease_id"], "disease_name": right["ground_truth_disease_name"]},
            ],
            "hpo_terms": union,
            "n_union_hpo": len(union),
            "patient_profile_similarity_resnik_sbma": float(row["patient_profile_similarity_resnik_sbma"]),
            "patient_hpo_intersection_count": int(row["patient_hpo_intersection_count"]),
            "min_member_hpo_count": min(len(left_terms), len(right_terms)),
            "subsumption_fraction_a_in_b": subsumption_a_in_b,
            "subsumption_fraction_b_in_a": subsumption_b_in_a,
            "max_subsumption_fraction": max(subsumption_a_in_b, subsumption_b_in_a),
        })
    return pairs


def rebuild_singles(sources: dict[str, dict]) -> list[dict]:
    return [
        {
            "case_id": source_id,
            "source_case_id": source_id,
            "truth": [{"disease_id": row["ground_truth_disease_id"],
                       "disease_name": row["ground_truth_disease_name"]}],
            "hpo_terms": row["hpo_terms"].split(";"),
            "n_hpo": int(row["hpo_count"]),
            "rarebench_truth_ids": row["rarebench_truth_ids"],
            "department": row["department"],
        }
        for source_id, row in sorted(sources.items())
    ]


def run_qc(singles: list[dict], pairs: list[dict], quotas: dict[str, int]) -> dict:
    membership: list[str] = []
    for pair in pairs:
        membership.extend([pair["source_case_a"], pair["source_case_b"]])
    counts = Counter(membership)
    duplicate_ids = Counter(pair["pair_id"] for pair in pairs)
    degenerate = [
        pair["pair_id"] for pair in pairs
        if pair["max_subsumption_fraction"] >= DEGENERATE_MAX_SUBSUMPTION
        or pair["min_member_hpo_count"] < DEGENERATE_MIN_MEMBER_HPO
    ]
    tier_counts = Counter(pair["tier"] for pair in pairs)
    qc = {
        "passed": None,
        "n_singles": len(singles),
        "n_pairs": len(pairs),
        "n_sources_used_exactly_once": sum(1 for count in counts.values() if count == 1),
        "n_sources_used_zero_or_multiple_times": sum(1 for count in counts.values() if count != 1),
        "n_distinct_sources_in_pairs": len(counts),
        "perfect_matching_holds": len(counts) == len(singles) and all(c == 1 for c in counts.values()),
        "duplicate_pair_id_count": sum(1 for count in duplicate_ids.values() if count > 1),
        "same_disease_pair_count": sum(1 for pair in pairs
                                       if pair["truth"][0]["disease_id"] == pair["truth"][1]["disease_id"]),
        "union_error_count": sum(1 for pair in pairs if pair["n_union_hpo"] != len(set(pair["hpo_terms"]))),
        "tier_counts": dict(tier_counts),
        "tier_counts_match_quota": dict(tier_counts) == quotas,
        "degenerate_pair_count": len(degenerate),
        "degenerate_pair_ids": degenerate,
        "degenerate_thresholds": {"max_subsumption_fraction_gte": DEGENERATE_MAX_SUBSUMPTION,
                                  "min_member_hpo_count_lt": DEGENERATE_MIN_MEMBER_HPO},
    }
    qc["passed"] = (qc["perfect_matching_holds"] and qc["duplicate_pair_id_count"] == 0
                    and qc["same_disease_pair_count"] == 0 and qc["union_error_count"] == 0
                    and qc["tier_counts_match_quota"])
    return qc


# ---------------------------------------------------------------------------
# Comparison against the frozen authority (canonical IDs only, never row order)
# ---------------------------------------------------------------------------

def compare_by_id(rebuilt: list[dict], frozen: list[dict], key: str, label: str,
                  checks: list[dict]) -> None:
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

    # Field-by-field, per canonical ID.  Row order is irrelevant throughout.
    fields = sorted({field for row in frozen for field in row})
    for field in fields:
        bad = [case_id for case_id in sorted(frozen_by_id)
               if rebuilt_by_id[case_id].get(field, "<absent>") != frozen_by_id[case_id][field]]
        checks.append({
            "check": f"{label}: field {field}",
            "pass": not bad,
            "detail": f"{len(frozen_by_id) - len(bad)}/{len(frozen_by_id)} identical"
                      + (f"; first mismatch {bad[0]}" if bad else ""),
        })


def serialize(rows: list[dict]) -> str:
    """Byte-for-byte the frozen JSONL encoding (sorted keys, one row per line)."""
    return "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, help="also write the rebuilt artifacts to this directory")
    parser.add_argument("--json", action="store_true", help="emit the check list as JSON")
    args = parser.parse_args()

    sources = load_sources()
    candidates = load_candidate_pairs()
    quotas, pool_sizes = assign_quotas(candidates)
    selection = selected_candidate_ids()
    pairs = rebuild_pairs(selection, candidates, sources, quotas)
    singles = rebuild_singles(sources)
    qc = run_qc(singles, pairs, quotas)

    frozen_singles = read_jsonl(FROZEN / "frozen_singles.jsonl")
    frozen_pairs = read_jsonl(FROZEN / "frozen_pairs.jsonl")
    frozen_qc = json.loads((FROZEN / "quality_control.json").read_text(encoding="utf-8"))
    frozen_manifest = json.loads((FROZEN / "manifest.json").read_text(encoding="utf-8"))

    checks: list[dict] = []

    # Counts are recomputed from the artifacts themselves, never hard-coded here.
    checks.append({"check": "source cases: count agrees with the frozen freeze",
                   "pass": len(singles) == len(frozen_singles),
                   "detail": f"rebuilt {len(singles)}, frozen {len(frozen_singles)}"})
    checks.append({"check": "pairs: count agrees with the frozen freeze",
                   "pass": len(pairs) == len(frozen_pairs),
                   "detail": f"rebuilt {len(pairs)}, frozen {len(frozen_pairs)}"})
    checks.append({"check": "tier quotas recomputed from the candidate pool",
                   "pass": quotas == frozen_manifest["construction"]["tier_quotas"],
                   "detail": f"{quotas} vs manifest {frozen_manifest['construction']['tier_quotas']}"})
    checks.append({"check": "candidate-pool tier sizes agree with the manifest",
                   "pass": pool_sizes == frozen_manifest["construction"]["tier_pool_sizes_at_source"],
                   "detail": str(pool_sizes)})
    checks.append({"check": "pair disjointness: every source used exactly once",
                   "pass": qc["perfect_matching_holds"],
                   "detail": f"{qc['n_sources_used_exactly_once']}/{qc['n_distinct_sources_in_pairs']} "
                             f"sources used exactly once"})
    checks.append({"check": "no same-disease pair",
                   "pass": qc["same_disease_pair_count"] == 0,
                   "detail": str(qc["same_disease_pair_count"])})
    checks.append({"check": "quality control block reproduces the frozen one",
                   "pass": qc == frozen_qc,
                   "detail": "identical" if qc == frozen_qc
                             else f"differs in {sorted(k for k in qc if qc[k] != frozen_qc.get(k))}"})

    compare_by_id(singles, frozen_singles, "case_id", "singles", checks)
    compare_by_id(pairs, frozen_pairs, "pair_id", "pairs", checks)

    # Content hashes: the rebuilt serialization must be byte-identical.
    frozen_hashes = {}
    for line in (FROZEN / "hashes.txt").read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split()
            frozen_hashes[name] = digest
    for name, rows in (("frozen_singles.jsonl", singles), ("frozen_pairs.jsonl", pairs)):
        rebuilt_digest = hashlib.sha256(serialize(rows).encode("utf-8")).hexdigest()
        on_disk = sha256_file(FROZEN / name)
        checks.append({
            "check": f"{name}: sha256 of the rebuilt bytes",
            "pass": rebuilt_digest == frozen_hashes[name] == on_disk,
            "detail": f"rebuilt {rebuilt_digest[:16]}, manifest {frozen_hashes[name][:16]}, "
                      f"on disk {on_disk[:16]}",
        })

    # matched_pairs.csv: every column except the three trusted selection columns
    # is recomputed and compared, so the frozen selection record self-checks.
    frozen_matched = {row["pair_id"]: row for row in read_csv(FROZEN / "matched_pairs.csv")}
    recomputed_matched = {
        pair["pair_id"]: {
            "tier": pair["tier"],
            "pair_candidate_id": pair["pair_candidate_id"],
            "source_case_a": pair["source_case_a"],
            "source_case_b": pair["source_case_b"],
            "n_union_hpo": str(pair["n_union_hpo"]),
            "patient_hpo_intersection_count": str(pair["patient_hpo_intersection_count"]),
            "min_member_hpo_count": str(pair["min_member_hpo_count"]),
        }
        for pair in pairs
    }
    bad = [pair_id for pair_id, expected in recomputed_matched.items()
           if pair_id not in frozen_matched
           or any(frozen_matched[pair_id][field] != value for field, value in expected.items())]
    checks.append({
        "check": "matched_pairs.csv: derived columns recomputed",
        "pass": not bad and set(frozen_matched) == set(recomputed_matched),
        "detail": f"{len(recomputed_matched)} pairs" + (f"; first mismatch {bad[0]}" if bad else ""),
    })

    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "frozen_singles.jsonl").write_text(serialize(singles), encoding="utf-8")
        (args.out / "frozen_pairs.jsonl").write_text(serialize(pairs), encoding="utf-8")
        (args.out / "quality_control.json").write_text(json.dumps(qc, indent=2) + "\n", encoding="utf-8")

    failures = [check for check in checks if not check["pass"]]
    if args.json:
        print(json.dumps({"dataset": "rbl370_dual185", "checks": checks,
                          "failures": len(failures)}, indent=2))
    else:
        width = max(len(check["check"]) for check in checks)
        for check in checks:
            status = "PASS" if check["pass"] else "FAIL"
            print(f"  {check['check']:<{width}} .... {status}")
            if not check["pass"]:
                print(f"      {check['detail']}")
        print(f"\n{len(checks)} checks, {len(failures)} failures")

    if failures:
        print("SYNTHETIC_REBUILD_FAIL", file=sys.stderr)
        return 1
    # In --json mode the verdict goes to stderr so stdout stays parseable.
    print("SYNTHETIC_REBUILD_PASS", file=sys.stderr if args.json else sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
